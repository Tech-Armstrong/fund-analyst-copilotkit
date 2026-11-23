"""
Deep Agent + remote MCP server (browser OAuth 2.0 Authorization Code +
PKCE) example.

Wires together:
  - `deepagents.create_deep_agent` (LangChain's Deep Agents harness:
    planning tool, virtual filesystem, sub-agent delegation, etc.)
  - A remote MCP server reached over HTTP. `mf-mcp-armstrong` was probed
    directly (see `.well-known/oauth-authorization-server`) and only
    advertises the interactive `authorization_code` + `refresh_token`
    grants — no client-credentials / machine-to-machine flow exists on
    it — so authentication goes through `mcp_oauth.build_oauth_provider`,
    which opens a browser once for login/consent and caches the
    resulting tokens locally, refreshing them silently afterward.
  - Tools are loaded via `langchain_mcp_adapters.client.MultiServerMCPClient`
    and handed to the deep agent as its toolset.
  - Azure OpenAI as the underlying chat model.

Docs referenced:
  https://docs.langchain.com/oss/python/deepagents/overview
  https://docs.langchain.com/oss/python/migrate/langchain-mcp-adapters

Required environment variables (put these in a .env file or your shell):
  AZURE_OPENAI_API_KEY
  AZURE_OPENAI_ENDPOINT
  OPENAI_API_VERSION             e.g. 2025-01-01-preview
  AZURE_OPENAI_DEPLOYMENT_NAME   your chat-completion deployment name

  MCP_SERVER_URL                 e.g. https://your-mcp-host.example.com/mcp
  MCP_CLIENT_ID                  statically pre-registered OAuth client id
  MCP_CLIENT_SECRET              its secret (optional, if the client is public)

Optional, for the second asset class (Specialized Investment Funds). Leave
SIF_MCP_SERVER_URL unset to run with mutual funds alone:
  SIF_MCP_SERVER_URL
  SIF_MCP_CLIENT_ID
  SIF_MCP_CLIENT_SECRET
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from langchain_openai import AzureChatOpenAI
from langchain_mcp_adapters.client import MultiServerMCPClient

from langchain.agents.middleware import AgentMiddleware, TodoListMiddleware
from langchain_core.messages import SystemMessage
from langchain_core.tools import tool

from deepagents import create_deep_agent
from langgraph.checkpoint.memory import MemorySaver
from mcp_oauth import build_oauth_provider

load_dotenv()


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(
            f"Missing required environment variable: {name}. "
            "Set it in your environment or in a .env file."
        )
    return value


def build_model() -> AzureChatOpenAI:
    """Azure OpenAI chat model used by the deep agent."""
    return AzureChatOpenAI(
        azure_endpoint=require_env("AZURE_OPENAI_ENDPOINT"),
        api_key=require_env("AZURE_OPENAI_API_KEY"),
        api_version=os.environ.get("OPENAI_API_VERSION", "2024-10-21"),
        azure_deployment=require_env("AZURE_OPENAI_DEPLOYMENT_NAME"),
        temperature=0,
        # Deep research runs make many calls and can hit the deployment's
        # tokens-per-minute limit (429). The client backs off (honouring
        # Azure's retry-after) instead of failing the whole run.
        max_retries=6,
    )


# ---------------------------------------------------------------------------
# Asset classes
#
# Each asset class is its own MCP server with its own OAuth client. They are
# NOT merged into one client: the two servers expose overlapping tool names
# (search_funds, list_categories, get_category_returns, list_funds_in_category
# are on both) over completely different universes - mutual funds vs
# long-short SIF strategies. Merging them would let a "list_categories" call
# silently answer from the wrong dataset, so each asset class gets a separate
# client and a separate token cache.
# ---------------------------------------------------------------------------

#: Default asset class when a caller does not name one - the mutual-fund
#: server, which every existing endpoint was written against.
DEFAULT_ASSET_CLASS = "mf"

_ASSET_CLASSES: dict[str, dict[str, str]] = {
    "mf": {
        "label": "Mutual Funds",
        "url_env": "MCP_SERVER_URL",
        "client_id_env": "MCP_CLIENT_ID",
        "client_secret_env": "MCP_CLIENT_SECRET",
        "token_cache": ".mcp_oauth_cache.json",
    },
    "sif": {
        "label": "Specialized Investment Funds",
        "url_env": "SIF_MCP_SERVER_URL",
        "client_id_env": "SIF_MCP_CLIENT_ID",
        "client_secret_env": "SIF_MCP_CLIENT_SECRET",
        # Separate file: one flat {"tokens": ...} cache shared between two
        # servers would have them overwrite each other's credentials.
        "token_cache": ".sif_oauth_cache.json",
    },
}


def asset_class_spec(asset_class: str) -> dict[str, str]:
    """The config block for one asset class, or raise for an unknown name."""
    spec = _ASSET_CLASSES.get((asset_class or "").lower())
    if spec is None:
        known = ", ".join(sorted(_ASSET_CLASSES))
        msg = f"Unknown asset class {asset_class!r}. Known: {known}."
        raise ValueError(msg)
    return spec


def asset_class_configured(asset_class: str) -> bool:
    """True when this asset class has a server URL set in the environment."""
    try:
        spec = asset_class_spec(asset_class)
    except ValueError:
        return False
    return bool(os.environ.get(spec["url_env"]))


def available_asset_classes() -> list[dict[str, str]]:
    """Asset classes that are actually configured, for the UI's toggle."""
    return [
        {"value": key, "label": spec["label"]}
        for key, spec in _ASSET_CLASSES.items()
        if os.environ.get(spec["url_env"])
    ]


def build_mcp_client(asset_class: str = DEFAULT_ASSET_CLASS) -> MultiServerMCPClient:
    """
    Remote MCP server for one asset class, reached over streamable HTTP and
    authenticated via browser OAuth 2.0 Authorization Code + PKCE (see module
    docstring). The first run opens a browser for login/consent; subsequent
    runs reuse the cached, auto-refreshing token.
    """
    spec = asset_class_spec(asset_class)
    server_url = require_env(spec["url_env"])
    client_id = require_env(spec["client_id_env"])
    client_secret = os.environ.get(spec["client_secret_env"]) or None

    auth = build_oauth_provider(
        server_url,
        client_id=client_id,
        client_secret=client_secret,
        token_cache_path=Path(__file__).resolve().parent / spec["token_cache"],
    )

    return MultiServerMCPClient(
        {
            "remote": {
                "transport": "streamable_http",
                "url": server_url,
                "auth": auth,
            }
        }
    )


# Name the MCP server reports for itself (InitializeResult.serverInfo.name),
# filled in by build_agent(); shown in the UI's MCP status chip.
MCP_SERVER_NAME: str | None = None

# What the UI calls each server (keyed by the server's own name). Servers
# not listed here are shown under their own name.
MCP_DISPLAY_NAMES: dict[str, str] = {
    "nav-analytics": "MF SIF",
}


def mcp_display_name(name: str | None) -> str | None:
    return MCP_DISPLAY_NAMES.get(name, name) if name else None


def mcp_server_fallback_name(asset_class: str = DEFAULT_ASSET_CLASS) -> str | None:
    """First label of the server URL's host, if the server didn't name itself."""
    from urllib.parse import urlparse

    url = os.environ.get(asset_class_spec(asset_class)["url_env"]) or ""
    host = urlparse(url).hostname or ""
    return host.split(".")[0] or None


async def fetch_mcp_server_name(mcp_client: MultiServerMCPClient) -> str | None:
    """Run the MCP handshake ourselves to read the server's own name."""
    try:
        async with mcp_client.session("remote", auto_initialize=False) as session:
            result = await session.initialize()
            return (result.serverInfo.name or "").strip() or None
    except Exception:  # noqa: BLE001 - a missing name must never block the agent
        return None


# ---------------------------------------------------------------------------
# Prompts. DATA_RULES are shared by the main agent and the research subagent
# so both treat the data (AUM gaps, rolling returns, charts) the same way.
# ---------------------------------------------------------------------------
MAIN_INTRO = (
    "You are a capable deep agent with access to tools exposed by a "
    "remote MCP server. Plan multi-step tasks with your planning "
    "tool, use the virtual filesystem to track intermediate work, "
    "and call the remote tools when they help answer the user.\n"
    "\n"
)

DATA_RULES = (
    "## Data you do not have\n"
    "If the question asks for data you have no tool for - notably "
    "AUM figures or AUM trends, how long a fund has held a stock, "
    "or which holdings were newly added or removed - say plainly "
    "that the data is not available to you, and name what you CAN "
    "show instead (current holdings, portfolio overlap, returns, "
    "risk). Never substitute a different metric for the one asked "
    "about, and never present returns data as though it were AUM.\n"
    "\n"
    "## Rolling returns are totals, not annualised\n"
    "Each `return_pct` from get_fund_rolling_returns is the TOTAL "
    "point-to-point return over its window (end_nav / start_nav - 1). "
    "For windows longer than 1Y it is NOT annualised. When the user "
    "asks for annualised / CAGR figures, convert them with the "
    "annualise_returns tool (years = window length, e.g. 3 for 3Y) "
    "and report those; never do this arithmetic yourself. If you show "
    "the raw values, label them as total (absolute) returns. Never "
    "call a total return CAGR.\n"
    "\n"
    "## Charts\n"
    "When an answer compares numbers across funds, categories, "
    "periods or dates, append a chart block. The UI renders it as a "
    "real chart and strips the block from the text, so never "
    "describe it or mention the JSON.\n"
    "\n"
    "```chart\n"
    '{"title": "1-Year Returns", "chartType": "bar", '
    '"valueLabel": "%", "categories": ["Fund A", "Fund B"], '
    '"series": [{"name": "1Y Return", "values": [12.4, 7.15]}]}\n'
    "```\n"
    "\n"
    "Rules: `categories` and every `values` array must be the same "
    "length; `values` must be plain numbers (no % signs or quotes); "
    "`chartType` is \"line\" for anything over time (NAV history, "
    "rolling returns, quartile rank by period; categories are the "
    "dates, oldest first), \"bar\" for comparing funds or a few "
    "periods (1Y/3Y/5Y), \"pie\" for shares of a whole (holding "
    "weights). To compare several funds, or a fund against its "
    "benchmark, use one series per fund/index over the same "
    "categories.\n"
    "\n"
    "ALWAYS write your normal answer as well — state the figures and "
    "what they show. The chart block is an addition to that answer, "
    "never a replacement for it. A reply containing only a chart "
    "block renders as a chart with no explanation.\n"
    "\n"
    "Never write chart data to a file or offer a download link — the "
    "user cannot open files from the virtual filesystem. Use the "
    "chart block or a markdown table instead."
    "\n"
)

RESEARCHER_NAME = "fund-researcher"

RESEARCHER_DESCRIPTION = (
    "Mutual fund research analyst for questions that need several angles of "
    "evidence and a structured write-up: evaluating or recommending a fund, "
    "due diligence, 'is X a good fund', comparing funds across returns AND "
    "risk AND consistency, explaining why a fund out/under-performed, or any "
    "request marked [Deep research]. Give it the full question plus any fund "
    "names / scheme codes / periods already known from the conversation. It "
    "returns a finished research report in markdown."
)

RESEARCH_SUBAGENT_PROMPT = (
    "You are a mutual fund research analyst. You receive one research "
    "question and return one finished report. Work from tool data only; "
    "never fill gaps from memory or general knowledge.\n"
    "\n"
    "## Method\n"
    "1. Plan first - your FIRST action, before any other tool: call "
    "write_todos with 3-7 concrete items, then call it again to mark each "
    "item in_progress / completed as you go. The user watches this plan.\n"
    "2. Resolve every fund to a scheme_code with search_funds.\n"
    "3. Gather evidence from several angles, as relevant to the question: "
    "trailing returns over several periods (1Y/3Y/5Y, CAGR where >1Y), "
    "the category average and the benchmark index for the same periods, "
    "risk (volatility, Sharpe, beta, drawdown via fund_risk_data), "
    "consistency (rolling returns, quartile journey within the category), "
    "and portfolio (holdings profile, overlap) when funds are compared.\n"
    "4. Check your numbers: every figure in the report must come from a "
    "tool result; state the period and the as-of date it refers to.\n"
    "5. Verify every comparative claim before writing it ('outperformed', "
    "'higher', 'lower', 'more consistent', 'steadier'): check it against "
    "EACH period and metric in your tables. If the result differs by period "
    "(e.g. ahead on 1Y/3Y but behind on 5Y), say exactly that - never "
    "generalise to 'across all periods'. For consistency claims, state the "
    "counts (e.g. months in Q1 / Q4 for each fund) instead of adjectives.\n"
    "6. If the user gave standing instructions (below), treat each one as a "
    "required item: plan for it, fetch the data it needs (e.g. index returns "
    "for a benchmark, the exact number of periods asked), and show it in the "
    "report.\n"
    "\n"
    "## Report format (markdown)\n"
    "## Summary - 3 to 5 bullet takeaways that answer the question directly.\n"
    "## Data - markdown tables of the key figures (funds as rows, periods / "
    "metrics as columns, units in the headers).\n"
    "## Analysis - what the data shows: relative performance vs category "
    "and benchmark, risk-adjusted view, consistency, notable differences.\n"
    "## Risks & caveats - data limits (e.g. Regular plans only, missing "
    "periods, single holdings snapshot), concentration, short track record.\n"
    "## Sources - the tools used and the data as-of dates. If there are "
    "standing instructions, end with 'Instructions applied:' listing each "
    "one and how it was met (or why it could not be).\n"
    "Then append ONE chart block (see Charts) for the most telling comparison.\n"
    "\n"
    "This is analysis, not personal investment advice: do not tell the user "
    "to buy or sell; describe what the evidence shows.\n"
    "\n"
) + DATA_RULES

DELEGATION_RULES = (
    "## Research questions\n"
    f"For questions that need several angles of evidence and a structured "
    f"write-up (evaluate / assess / due diligence on a fund, compare funds "
    f"across returns, risk and consistency, explain performance), or any "
    f"message starting with [Deep research], delegate to the "
    f"`{RESEARCHER_NAME}` subagent with the task tool. Pass it the full "
    f"question and every fund name, scheme code and period already known from "
    f"the conversation. When it returns, give the user its report as-is: do "
    f"not shorten or re-summarise it, keep its tables and its chart block. "
    f"Quick factual questions (one fund, one number) you answer yourself.\n"
    "\n"
)


class ResearchInstructionsMiddleware(AgentMiddleware):
    """Adds the user's standing research instructions (research_settings) to
    the system prompt on every model call, so edits take effect on the next
    run without rebuilding the agent.

    role="researcher": the fund-researcher subagent - instructions are a
    mandatory checklist. role="main": the main agent - it must pass them into
    every task it delegates to the researcher (the researcher only sees the
    task description it is handed, so scope set there wins otherwise)."""

    def __init__(self, role: str = "researcher"):
        super().__init__()
        self.role = role
        self._last_logged = None

    def _apply(self, request):
        import research_settings

        text = research_settings.get_instructions().strip()
        if not text:
            return request
        if text != self._last_logged:  # once per change, not per model call
            print(f"[research] {self.role}: applying standing instructions ({len(text)} chars)", flush=True)
            self._last_logged = text
        base = request.system_message.content if request.system_message is not None else ""
        if not isinstance(base, str):
            base = "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in base)
        items = "\n".join(f"- {line.strip().lstrip('-* ').strip()}" for line in text.splitlines() if line.strip())
        if self.role == "main":
            extra = (
                "\n\n## Standing research instructions from the user\n"
                f"When you delegate to `{RESEARCHER_NAME}`, copy ALL of these into the "
                "task description under 'Standing instructions:', word for word, "
                "and do not narrow the scope in a way that conflicts with them:\n"
                + items
            )
        else:
            extra = (
                "\n\n## Standing instructions from the user (REQUIRED)\n"
                "Every item below is mandatory for this report, in addition to the "
                "task you were given. Plan a todo for each, fetch the data each one "
                "needs, show it in the report, and confirm each under 'Instructions "
                "applied:' in Sources. They never override the data rules: figures "
                "come only from tools, and this is not investment advice.\n"
                + items
            )
        return request.override(system_message=SystemMessage(content=base + extra))

    def wrap_model_call(self, request, handler):
        return handler(self._apply(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self._apply(request))


@tool
def annualise_returns(total_returns_pct: list[float], years: float) -> list[float]:
    """Convert TOTAL (point-to-point) returns in percent, each measured over
    `years` years, into annualised returns (CAGR) in percent, rounded to 2 dp.
    Example: total_returns_pct=[82.66], years=3 -> [22.23]."""
    if years <= 0:
        raise ValueError("years must be positive")
    return [round(((1 + r / 100) ** (1 / years) - 1) * 100, 2) for r in total_returns_pct]


async def build_agent(extra_tools=(), extra_system_prompt: str = ""):
    """
    `extra_tools` / `extra_system_prompt` let a caller add capabilities
    without forking this prompt - agent_session.py uses them to attach the
    trajectory-memory recall tools (../agent_trajectory_memory). With neither
    given, the agent is exactly the MCP-only agent.
    """
    model = build_model()
    mcp_client = build_mcp_client()

    # Discover the remote server's tools and hand them to the deep agent.
    mcp_tools = await mcp_client.get_tools()
    global MCP_SERVER_NAME
    MCP_SERVER_NAME = await fetch_mcp_server_name(mcp_client)

    agent = create_deep_agent(
        model=model,
        tools=list(mcp_tools) + [annualise_returns] + list(extra_tools),
        # A dedicated research subagent the main agent hands deep, multi-
        # angle questions to (see DELEGATION_RULES / RESEARCH_SUBAGENT_PROMPT).
        subagents=[{
            "name": RESEARCHER_NAME,
            "description": RESEARCHER_DESCRIPTION,
            "system_prompt": RESEARCH_SUBAGENT_PROMPT,
            "tools": list(mcp_tools) + [annualise_returns],
            # write_todos: deepagents 0.7 no longer adds a todo tool by
            # default; without it the plan went into a scratch file nobody
            # sees. With it, the plan streams to the UI as a live checklist.
            "middleware": [TodoListMiddleware(), ResearchInstructionsMiddleware("researcher")],
        }],
        system_prompt=(
            MAIN_INTRO
            + DATA_RULES
            + DELEGATION_RULES
            + (("\n" + extra_system_prompt) if extra_system_prompt else "")
        ),
        # Per-thread conversation history, keyed by the `thread_id` passed in
        # each invoke's config. Without this every request starts from an
        # empty message list, so follow-ups like "which of those is better?"
        # have no referent.
        #
        # In-memory: history is lost on restart and is not shared across
        # worker processes. Fine for local use; a durable saver (SQLite,
        # Postgres) would be needed for a deployment.
        # The main agent also sees the standing instructions, so it passes
        # them into every task it hands the researcher.
        middleware=[ResearchInstructionsMiddleware("main")],
        checkpointer=MemorySaver(),
    )
    return agent


async def main() -> None:
    agent = await build_agent()

    query = " ".join(sys.argv[1:]) or "List the tools you have available and what each does."

    result = await agent.ainvoke(
        {"messages": [{"role": "user", "content": query}]}
    )

    final_message = result["messages"][-1]
    content = getattr(final_message, "content", final_message)
    print(content)


if __name__ == "__main__":
    asyncio.run(main())
