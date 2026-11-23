"""
Browser-based OAuth 2.0 Authorization Code + PKCE flow for the MCP SDK's
`OAuthClientProvider`, used to authenticate against `mf-mcp-armstrong`.

Probing the server directly (`.well-known/oauth-authorization-server`)
showed:
  - grant_types_supported: only authorization_code + refresh_token
    (no client_credentials — no machine-to-machine flow exists here)
  - no `registration_endpoint` — Dynamic Client Registration (RFC 7591)
    is NOT supported, so `OAuthClientProvider`'s normal auto-register
    step 404s.

So the pre-issued MCP_CLIENT_ID / MCP_CLIENT_SECRET are a *statically
registered* OAuth client, meant to be used as the `client_id`/
`client_secret` in the authorization_code exchange (per
`token_endpoint_auth_methods_supported: client_secret_post/basic`) —
not for a client-credentials grant. `FileTokenStorage` below pre-seeds
that static client info so `OAuthClientProvider` skips registration
entirely and goes straight to the browser authorize step.

On first use this opens the user's default browser at the server's
`/authorize` endpoint, runs a short-lived local HTTP server to catch the
redirect (code + state), exchanges the code for tokens at `/token`, and
caches the resulting tokens to a local JSON file so later runs can
refresh silently without a browser prompt.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from mcp.client.auth import OAuthClientProvider
from mcp.shared.auth import (
    OAuthClientInformationFull,
    OAuthClientMetadata,
    OAuthToken,
)

# The redirect URI sent to the auth server must exactly match one of
# this OAuth client's registered redirect URIs (OAUTH_REDIRECT_URIS):
# http://localhost:8000/api/mcp/callback — so the hostname here must
# stay the literal string "localhost".
DEFAULT_CALLBACK_REDIRECT_HOST = "localhost"
# The local server actually binds to 127.0.0.1 rather than resolving
# "localhost" itself, to avoid IPv4/IPv6 ambiguity on Windows.
DEFAULT_CALLBACK_BIND_HOST = "127.0.0.1"
DEFAULT_CALLBACK_PORT = 8000
DEFAULT_CALLBACK_PATH = "/api/mcp/callback"
# Anchored to THIS file's directory so the cache location never depends on
# the process working directory.
DEFAULT_TOKEN_CACHE_PATH = Path(__file__).resolve().parent / ".mcp_oauth_cache.json"
# Where the callback tab is sent once the code is captured — the frontend,
# so the user lands back in the app instead of on a dead "close this tab"
# page. Override with FRONTEND_URL if the UI runs somewhere else.
DEFAULT_RETURN_URL = os.environ.get("FRONTEND_URL", "http://localhost:3000")

_CALLBACK_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Connected</title>
<meta http-equiv="refresh" content="1;url=__RETURN_URL__">
<style>
  body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
       background:#fdfdfb;color:#1a1d17;
       font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
  .c{text-align:center}
  .d{width:34px;height:34px;margin:0 auto 16px;border-radius:50%;
     background:#0f6e6e;color:#fff;display:flex;align-items:center;
     justify-content:center;font-size:18px}
  h1{font-size:18px;font-weight:600;margin:0 0 6px}
  p{font-size:13px;color:#6f6b5e;margin:0}
  a{color:#0f6e6e}
</style>
</head>
<body>
  <div class="c">
    <div class="d">&#10003;</div>
    <h1>Connected to MCP</h1>
    <p>Returning to Fund Analyst&hellip; <a href="__RETURN_URL__">Go now</a></p>
  </div>
  <script>setTimeout(function(){location.replace("__RETURN_URL__")},900)</script>
</body>
</html>"""


class FileTokenStorage:
    """
    Persists OAuth tokens to a local JSON file so the browser login is
    only needed once. Client info (id/secret) is pre-seeded from a
    statically registered client and always returned as-is — never
    overwritten — since this server has no registration endpoint for
    `OAuthClientProvider` to register a new one against.
    """

    def __init__(
        self,
        static_client_info: OAuthClientInformationFull,
        path: Path = DEFAULT_TOKEN_CACHE_PATH,
    ) -> None:
        self._static_client_info = static_client_info
        self._path = path

    def _read(self) -> dict:
        if not self._path.exists():
            return {}
        try:
            return json.loads(self._path.read_text())
        except (json.JSONDecodeError, OSError):
            return {}

    def _write(self, data: dict) -> None:
        self._path.write_text(json.dumps(data, indent=2))

    async def get_tokens(self) -> OAuthToken | None:
        data = self._read().get("tokens")
        return OAuthToken.model_validate(data) if data else None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        data = self._read()
        data["tokens"] = json.loads(tokens.model_dump_json())
        self._write(data)

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        return self._static_client_info

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        # No-op: this server has no registration endpoint, so client info
        # is always the statically pre-registered client, never something
        # the provider registers itself.
        pass


async def _open_browser_redirect_handler(authorization_url: str) -> None:
    webbrowser.open(authorization_url)


def _make_callback_handler(
    host: str, port: int, path: str, return_url: str = DEFAULT_RETURN_URL
):
    """
    Runs a one-shot local HTTP server (stdlib `http.server`, in a
    background thread) on `http://{host}:{port}{path}` to capture the
    `code`/`state` query params from the OAuth redirect, then shuts
    itself down. The tab is bounced back to `return_url` (the frontend)
    so the user ends up in the app, not on a dead callback page.
    """

    async def callback_handler() -> tuple[str, str | None]:
        result: dict[str, str | None] = {"code": None, "state": None}
        done = threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 (stdlib method name)
                if urlparse(self.path).path != path:
                    self.send_response(404)
                    self.end_headers()
                    return

                query = parse_qs(urlparse(self.path).query)
                result["code"] = query.get("code", [None])[0]
                result["state"] = query.get("state", [None])[0]

                # Send the page BEFORE this one-shot server shuts down, and
                # bounce the tab back to the app rather than leaving the user
                # on a dead end. The redirect is client-side because a 302
                # would be followed after the socket is already closing.
                body = _CALLBACK_PAGE.replace("__RETURN_URL__", return_url).encode(
                    "utf-8"
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()

                done.set()

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                pass  # silence default request logging

        server = HTTPServer((host, port), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        try:
            while not done.is_set():
                await asyncio.sleep(0.1)
        finally:
            server.shutdown()
            thread.join(timeout=5)

        if not result["code"]:
            raise RuntimeError("OAuth callback did not receive an authorization code.")

        return result["code"], result["state"]

    return callback_handler


def build_oauth_provider(
    server_url: str,
    *,
    client_id: str,
    client_secret: str | None = None,
    callback_redirect_host: str = DEFAULT_CALLBACK_REDIRECT_HOST,
    callback_bind_host: str = DEFAULT_CALLBACK_BIND_HOST,
    callback_port: int = DEFAULT_CALLBACK_PORT,
    callback_path: str = DEFAULT_CALLBACK_PATH,
    token_cache_path: Path = DEFAULT_TOKEN_CACHE_PATH,
    scope: str | None = None,
    return_url: str = DEFAULT_RETURN_URL,
) -> OAuthClientProvider:
    """
    Builds an `httpx.Auth`-compatible OAuth provider for use as the `auth`
    field on a streamable-HTTP MCP connection, using a pre-registered
    static client (id + optional secret) since the server has no
    registration endpoint. Handles the browser authorization-code+PKCE
    dance and token refresh, backed by a local file cache.

    `callback_redirect_host`/`callback_port`/`callback_path` must
    together form one of the redirect URIs already registered for this
    client on the server (its OAUTH_REDIRECT_URIS setting) — the
    defaults match `http://localhost:8000/api/mcp/callback`.
    `callback_bind_host` is the local address the callback server
    actually listens on (127.0.0.1 by default), which may differ from
    the redirect URI's hostname.
    """
    redirect_uri = f"http://{callback_redirect_host}:{callback_port}{callback_path}"

    client_metadata = OAuthClientMetadata(
        redirect_uris=[redirect_uri],
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        scope=scope,
        client_name="deep-agents-mcp-client",
        token_endpoint_auth_method="client_secret_post" if client_secret else "none",
    )

    static_client_info = OAuthClientInformationFull(
        redirect_uris=[redirect_uri],
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        scope=scope,
        client_name="deep-agents-mcp-client",
        token_endpoint_auth_method="client_secret_post" if client_secret else "none",
        client_id=client_id,
        client_secret=client_secret,
    )

    return OAuthClientProvider(
        server_url=server_url,
        client_metadata=client_metadata,
        storage=FileTokenStorage(static_client_info, token_cache_path),
        redirect_handler=_open_browser_redirect_handler,
        callback_handler=_make_callback_handler(
            callback_bind_host, callback_port, callback_path, return_url
        ),
    )
