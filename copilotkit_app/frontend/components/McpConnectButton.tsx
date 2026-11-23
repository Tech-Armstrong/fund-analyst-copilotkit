"use client";

import { useCallback, useEffect, useRef, useState } from "react";

// Test_backend's FastAPI server (server.py), called directly from the
// browser — it's a separate process from the Next.js server and exposes
// /mcp-status + /mcp-connect outside the AG-UI protocol, so this bypasses
// the /api/copilotkit proxy on purpose. Override if Test_backend runs
// somewhere other than localhost:8001.
const DEEP_AGENT_URL =
  process.env.NEXT_PUBLIC_DEEP_AGENT_URL ?? "http://127.0.0.1:8001";

type McpState = "not_connected" | "connecting" | "connected" | "error" | "unreachable";

interface StatusResponse {
  state: Exclude<McpState, "unreachable">;
  error: string | null;
  /** The MCP server's own name (serverInfo.name), or its host as a fallback. */
  server?: string | null;
}

const LABEL: Record<McpState, string> = {
  not_connected: "Connect to MCP",
  connecting: "Connecting…",
  connected: "MCP Connected",
  error: "Retry MCP Connection",
  unreachable: "Deep agent backend unreachable",
};

// One-line status chip (top of the sidebar): server name + state, clickable
// only when there is something to do.
const SHORT_LABEL: Record<McpState, (name: string) => string> = {
  not_connected: (n) => `Connect ${n}`,
  connecting: (n) => `Connecting ${n}…`,
  connected: (n) => `${n} · connected`,
  error: (n) => `Retry ${n}`,
  unreachable: () => "Backend offline",
};

/**
 * Lets the user trigger the Test_backend deep agent's MCP OAuth + tool
 * discovery from the browser instead of a terminal. Clicking "Connect"
 * calls POST /mcp-connect, which may open a browser tab on the machine
 * running Test_backend for the OAuth consent step (see mcp_oauth.py);
 * this component then polls GET /mcp-status until it settles.
 */
export function McpConnectButton({ compact = false }: { compact?: boolean }) {
  const [state, setState] = useState<McpState>("not_connected");
  const [error, setError] = useState<string | null>(null);
  const [server, setServer] = useState<string | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const stopPolling = useCallback(() => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }, []);

  const fetchStatus = useCallback(async (): Promise<StatusResponse | null> => {
    try {
      const res = await fetch(`${DEEP_AGENT_URL}/mcp-status`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return (await res.json()) as StatusResponse;
    } catch {
      return null;
    }
  }, []);

  const refresh = useCallback(async () => {
    const status = await fetchStatus();
    if (!status) {
      setState("unreachable");
      return;
    }
    setState(status.state);
    setError(status.error);
    if (status.server) setServer(status.server);
    if (status.state !== "connecting") {
      stopPolling();
    }
  }, [fetchStatus, stopPolling]);

  useEffect(() => {
    refresh();
    return stopPolling;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const connect = useCallback(async () => {
    setState("connecting");
    setError(null);
    try {
      const res = await fetch(`${DEEP_AGENT_URL}/mcp-connect`, { method: "POST" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
    } catch {
      setState("unreachable");
      return;
    }
    stopPolling();
    pollRef.current = setInterval(refresh, 1500);
  }, [refresh, stopPolling]);

  const clickable = state === "not_connected" || state === "error" || state === "unreachable";

  const hint =
    state === "connected"
      ? `Connected to the ${server ?? "remote"} MCP server`
      : state === "connecting"
      ? "Waiting for MCP connection (a browser tab may have opened for login)"
      : state === "unreachable"
      ? `Can't reach ${DEEP_AGENT_URL} - is Test_backend running? Click to retry.`
      : state === "error"
      ? `MCP connection failed - click to retry.${error ? `

${error}` : ""}`
      : "Connect the deep agent to the remote MCP server";

  if (compact) {
    return (
      <div className="mcp-compact">
        <button
          className={`mcp-chip mcp-chip-${state}`}
          onClick={connect}
          disabled={!clickable}
          title={hint}
        >
          <span className={`mcp-dot mcp-dot-${state}`} />
          {SHORT_LABEL[state](server ?? "MCP")}
        </button>
        {state === "connecting" && (
          <p className="muted-caption mcp-compact-note">
            Finish sign-in in the tab that opened; this updates by itself.
          </p>
        )}
      </div>
    );
  }

  return (
    <div>
      <button
        className={`btn ${state === "connected" ? "btn-success" : "btn-secondary"}`}
        onClick={connect}
        disabled={!clickable}
        title={
          state === "connected"
            ? "Already connected to the remote MCP server"
            : state === "connecting"
            ? "Waiting for MCP connection (a browser tab may have opened for login)"
            : undefined
        }
      >
        <span className={`mcp-dot mcp-dot-${state}`} />
        {LABEL[state]}
      </button>
      {state === "connecting" && (
        <p className="muted-caption" style={{ marginTop: 6 }}>
          If a browser tab opened asking you to sign in, complete it there —
          this will update automatically.
        </p>
      )}
      {state === "error" && error && (
        <details style={{ marginTop: 6 }}>
          <summary className="muted-caption">Connection failed — details</summary>
          <pre className="debug-box" style={{ whiteSpace: "pre-wrap" }}>
            {error}
          </pre>
        </details>
      )}
      {state === "unreachable" && (
        <p className="muted-caption" style={{ marginTop: 6 }}>
          Can&apos;t reach {DEEP_AGENT_URL} — is Test_backend running?
        </p>
      )}
    </div>
  );
}
