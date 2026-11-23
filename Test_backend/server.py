"""
FastAPI AG-UI backend: the LangChain deep agent + remote MCP server
(main.py in this directory), plus the Screener endpoints and trajectory
memory (trajectory_memory.py).

    cd Test_backend
    uvicorn server:app --port 8001 --loop asyncio:SelectorEventLoop

(On Windows the selector loop is required: the default proactor loop closes
the listening socket on `WinError 64` when a client drops mid-accept.)

Single worker only: trajectory memory holds the one connection to its .rl
graph file.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid

import anyio
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from ag_ui.core import (
    EventType,
    RunAgentInput,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    StateSnapshotEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
)
from ag_ui.encoder import EventEncoder

import agent_session
import research_settings
import trajectory_memory
import scorecard
import screener
import viz
import warmer

app = FastAPI(title="Deep Agent (Test_backend) AG-UI Backend")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Stream the response text in modest chunks so the UI renders progressively.
_CHUNK_SIZE = 60


@app.on_event("startup")
async def _startup() -> None:
    """Warm up the deep agent (builds the model + does MCP tool discovery).

    NOTE: on first run this may open a browser for the MCP OAuth
    authorization-code + PKCE consent step (see mcp_oauth.py). Watch the
    server logs / a popped browser tab the first time you start this.
    """
    err = await anyio.to_thread.run_sync(agent_session.warmup)
    if err:
        print("=" * 70)
        print("WARNING: deep agent backend failed to warm up at startup:")
        print(err)
        print("=" * 70)
    else:
        print("Deep Agent (Test_backend) ready.")

    # Fill the local NAV store in the background so the Screener's Quartile
    # tab serves from DuckDB (~37ms) instead of paying the remote journey
    # call (~66s for 13 quarters). Detached deliberately: startup must not
    # block on it, and the Quartile endpoint falls back to MCP for any
    # category the warmer hasn't reached yet.
    app.state.warm_task = asyncio.create_task(warmer.run(screener._call))


@app.on_event("shutdown")
async def _shutdown() -> None:
    task = getattr(app.state, "warm_task", None)
    if task:
        task.cancel()
    trajectory_memory.close()


# ----------------------------------------------------------------------
# Trajectory memory inspection (see trajectory_memory.py). Read-only.
# ----------------------------------------------------------------------


@app.get("/memory/status")
async def memory_status() -> dict:
    """Is the tool-call graph on, where is it, and how much is recorded."""
    return trajectory_memory.status()


@app.get("/memory/threads")
async def memory_threads(limit: int = 20) -> dict:
    """Most recently active threads with step and token counts."""
    s = trajectory_memory.store()
    if s is None:
        return {"enabled": False, "threads": []}
    rows = await anyio.to_thread.run_sync(s.budget)
    return {"enabled": True, "threads": rows[:limit]}


@app.get("/memory/graph/{thread_id}")
async def memory_graph(thread_id: str) -> dict:
    """One chat as graph data (steps + CALLED/ABOUT/RETRY_OF/SPAWNED links).
    Read-only inspection."""
    s = trajectory_memory.store()
    if s is None:
        return {"enabled": False}
    return await anyio.to_thread.run_sync(lambda: s.session_subgraph(thread_id))


@app.get("/memory/entities")
async def memory_entities(limit: int = 15, kind: str | None = None, name: str | None = None) -> dict:
    """Entities shared by the most chats; with kind+name, the chats that
    touched that one entity. Read-only inspection."""
    s = trajectory_memory.store()
    if s is None:
        return {"enabled": False}
    if kind and name:
        rows = await anyio.to_thread.run_sync(lambda: s.entity_sessions(kind, name))
        return {"entity": {"kind": kind, "name": name}, "sessions": rows}
    rows = await anyio.to_thread.run_sync(lambda: s.top_entities(limit))
    return {"entities": rows}


@app.get("/memory/threads/{thread_id}/steps")
async def memory_thread_steps(thread_id: str, n: int = 50) -> dict:
    """One thread's timeline, oldest first: user turns and every tool call."""
    s = trajectory_memory.store()
    if s is None:
        return {"enabled": False, "steps": []}
    rows = await anyio.to_thread.run_sync(lambda: s.latest_steps(thread_id, n))
    spawned = await anyio.to_thread.run_sync(lambda: s.spawned_in_session(thread_id))
    for r in rows:  # keep the payload readable
        if r.get("result") and len(r["result"]) > 300:
            r["result"] = r["result"][:300] + "..."
        if r["id"] in spawned:  # sub-agent `task` step -> the steps it made
            r["spawned"] = spawned[r["id"]]
    return {"enabled": True, "thread_id": thread_id, "steps": list(reversed(rows))}


# ----------------------------------------------------------------------
# Chats: the UI's chat list, built from trajectory memory's user turns.
# ----------------------------------------------------------------------


@app.get("/chats")
async def list_chats(limit: int = 50) -> dict:
    """Chats created from the app, most recently active first."""
    rows = await anyio.to_thread.run_sync(lambda: trajectory_memory.chats(limit))
    return {"enabled": trajectory_memory.active(), "chats": rows}


@app.get("/chats/{thread_id}/messages")
async def chat_messages(thread_id: str) -> dict:
    """
    A chat's transcript as AG-UI messages, ready for the frontend's
    setMessages(). A ```chart``` block in a stored answer is turned back into
    the render_visualization tool call the live stream would have sent.
    """
    turns = await anyio.to_thread.run_sync(lambda: trajectory_memory.chat_turns(thread_id))
    messages: list[dict] = []
    # Tool steps per answer (keyed by the answer's message id) for the UI's
    # collapsed "Used N tools" line. Kept outside `messages`: those must stay
    # plain AG-UI messages.
    steps: dict[str, list[dict]] = {}
    for t in turns:
        if t.get("steps"):
            steps[f"{t['id']}-a"] = t["steps"]
        messages.append({"id": f"{t['id']}-q", "role": "user", "content": t["question"]})
        if not t["ok"]:
            messages.append({"id": f"{t['id']}-a", "role": "assistant",
                             "content": f"_This turn failed: {t['error'] or 'unknown error'}_"})
            continue
        spec, text = viz.split_chart_block(t["answer"])
        spec = t.get("chart") or spec  # the chart actually shown, if saved
        msg: dict = {"id": f"{t['id']}-a", "role": "assistant", "content": text}
        if spec:
            msg["toolCalls"] = [{
                "id": f"{t['id']}-viz",
                "type": "function",
                "function": {"name": "render_visualization", "arguments": json.dumps(spec)},
            }]
        messages.append(msg)
    return {"thread_id": thread_id, "messages": messages, "steps": steps}


@app.delete("/chats/{thread_id}")
async def delete_chat(thread_id: str) -> dict:
    """Delete a chat everywhere memory holds it (the agent can no longer recall it)."""
    n = await anyio.to_thread.run_sync(lambda: trajectory_memory.delete_chat(thread_id))
    return {"thread_id": thread_id, "deleted_steps": n}


@app.get("/research/instructions")
async def get_research_instructions() -> dict:
    """The user's standing instructions for the fund-researcher subagent."""
    return research_settings.get()


@app.put("/research/instructions")
async def put_research_instructions(request: Request) -> dict:
    body = await request.json()
    return research_settings.set_instructions(str(body.get("instructions", "")))


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


@app.get("/screener/navstore-status")
async def screener_navstore_status() -> dict:
    """Warmer progress + what the local NAV store currently holds."""
    return warmer.status()


@app.get("/screener/navstore-verify")
async def screener_navstore_verify(
    category: str, year: int, quarter: int
) -> dict:
    """
    Spot-check the locally computed ranks/quartiles for one calendar quarter
    against the server's get_quartile_ranking. Exposed as an endpoint rather
    than a script because DuckDB holds an exclusive lock on the store file,
    so only this process can read it while the backend is running.
    """
    try:
        import navstore

        return await navstore.verify_against_server(
            screener._call, category, year, quarter
        )
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}


@app.get("/screener/asset-classes")
async def screener_asset_classes() -> dict:
    """
    The asset classes this deployment can serve — drives the UI's toggle.

    Only those with a server URL configured are listed, so a deployment
    without the SIF credentials simply shows one option instead of
    offering a toggle that cannot work.
    """
    import main as _main

    return {
        "asset_classes": _main.available_asset_classes(),
        "default": _main.DEFAULT_ASSET_CLASS,
    }


@app.get("/screener/capabilities")
async def screener_capabilities(asset_class: str = "mf") -> dict:
    """
    Which Screener tabs this asset class's server can actually drive.

    Derived from the server's live tool list rather than hardcoded, because
    the SIF server is expected to grow: when it gains fund_risk_data the
    Risk tab lights up with no frontend change. Each tab names the tools it
    needs; a tab is enabled only when all of them are present.
    """
    # Mirrors what each tab's endpoint actually calls in screener.py.
    required = {
        "returns": {"get_category_returns"},
        "risk": {"list_funds_in_category", "fund_risk_data"},
        "quartile": {"get_fund_quartile_journey"},
        "scorecard": {"list_funds_in_category", "fund_risk_data"},
    }
    try:
        available = await screener.tool_names(asset_class)
    except Exception as exc:  # noqa: BLE001
        return {"asset_class": asset_class, "tabs": {}, "error": str(exc)}

    tabs = {
        name: {
            "enabled": need <= available,
            "missing": sorted(need - available),
        }
        for name, need in required.items()
    }
    return {
        "asset_class": asset_class,
        "tabs": tabs,
        # Benchmark comparison needs the index tools, which only the mutual
        # fund server has today.
        "benchmarks": {"list_indices", "get_index_returns"} <= available,
        "search": "search_funds" in available,
    }


@app.get("/screener/categories")
async def screener_categories(asset_class: str = "mf") -> dict:
    """Category names for the Screener's dropdown."""
    try:
        return {
            "categories": await screener.list_categories(asset_class=asset_class)
        }
    except Exception as exc:  # noqa: BLE001 - surface as JSON, not a 500 page
        return {"categories": [], "error": str(exc)}


@app.get("/screener/indices")
async def screener_indices() -> dict:
    """Benchmark indices for the Screener's comparison picker."""
    try:
        return {"indices": await screener.list_indices()}
    except Exception as exc:  # noqa: BLE001
        return {"indices": [], "error": str(exc)}


def _benchmark_tickers(benchmarks: str | None) -> list[str]:
    """Split the comma-separated `benchmarks` query param into tickers."""
    if not benchmarks:
        return []
    return [t.strip() for t in benchmarks.split(",") if t.strip()]


@app.get("/screener/returns")
async def screener_returns(
    category: str, period: str = "1Y", benchmarks: str | None = None,
    asset_class: str = "mf",
) -> dict:
    """
    Ranked returns for one category — the Screener's Returns tab.

    Any tickers in `benchmarks` are fetched alongside and returned in a
    separate `benchmarks` list, so the UI can pin them above the funds
    rather than ranking them among the results.
    """
    try:
        data = await screener.category_returns(
            category, period, asset_class=asset_class
        )
        # Indices live only on the mutual-fund server; asking SIF for them
        # would raise and lose the returns rows we already have.
        tickers = _benchmark_tickers(benchmarks) if asset_class == "mf" else []
        if tickers:
            idx = await screener.index_returns(tickers, period)
            data["benchmarks"] = idx.get("results", [])
        return data
    except Exception as exc:  # noqa: BLE001
        return {"results": [], "error": str(exc)}


@app.get("/screener/risk")
async def screener_risk(
    category: str, window: str = "3Y", benchmarks: str | None = None
) -> dict:
    """Risk metrics for one category — the Screener's Risk tab."""
    try:
        data = await screener.category_risk(category, window)
        tickers = _benchmark_tickers(benchmarks)
        if tickers:
            idx = await screener.index_risk(tickers, window)
            data["benchmarks"] = idx.get("results", [])
        return data
    except Exception as exc:  # noqa: BLE001
        return {"results": [], "error": str(exc)}


@app.get("/screener/quartile")
async def screener_quartile(
    category: str, year: int, month: int | None = None, quarter: int | None = None
) -> dict:
    """Quartile ranking for one category over one calendar period."""
    try:
        return await screener.category_quartile(category, year, month, quarter)
    except Exception as exc:  # noqa: BLE001
        return {"results": [], "error": str(exc)}


@app.get("/screener/quartile-journey")
async def screener_quartile_journey(
    scheme_code: str, cadence: str = "quarter", periods: int = 12
) -> dict:
    """One fund's quartile-rank trend — the Quartile tab's Journey chart."""
    try:
        return await screener.fund_quartile_journey(scheme_code, cadence, periods)
    except Exception as exc:  # noqa: BLE001
        return {"points": [], "error": str(exc)}


@app.get("/screener/search-funds")
async def screener_search_funds(
    q: str, limit: int = 10, asset_class: str = "mf"
) -> dict:
    """Fund name search — the Quartile tab's custom-basket picker."""
    try:
        return {
            "candidates": await screener.search_funds(
                q, limit, asset_class=asset_class
            )
        }
    except Exception as exc:  # noqa: BLE001
        return {"candidates": [], "error": str(exc)}


@app.get("/screener/custom-quartiles")
async def screener_custom_quartiles(
    scheme_codes: str, cadence: str = "quarter", periods: int = 13
) -> dict:
    """
    Quartile history for a hand-picked, possibly cross-category basket.

    `scheme_codes` is comma-separated. Each fund keeps the quartile it holds
    within its OWN category — see screener.custom_basket_quartiles.
    """
    codes = [c.strip() for c in scheme_codes.split(",") if c.strip()]
    try:
        return await screener.custom_basket_quartiles(codes, cadence, periods)
    except Exception as exc:  # noqa: BLE001
        return {"period_labels": [], "all_funds": [], "error": str(exc)}


@app.get("/screener/quartile-insights")
async def screener_quartile_insights(
    category: str, cadence: str = "quarter", periods: int = 13
) -> dict:
    """
    The Quartile tab's data source: every fund's calendar-period quartile
    history (`all_funds`, driving the table) plus the Most Consistent /
    Most Volatile / Best / Worst panels below it — all from one upstream
    call. Slow on a cold cache (~46s for a large category, since the remote
    server fans out internally); the assembled result is cached so repeat
    visits are instant.
    """
    try:
        return await screener.category_quartile_insights(category, cadence, periods)
    except Exception as exc:  # noqa: BLE001
        return {"consistent": [], "volatile": [], "best": [], "worst": [], "error": str(exc)}


@app.get("/screener/scorecard")
async def screener_scorecard(
    category: str, window: str = "3Y", weights: str | None = None
) -> dict:
    """
    Weighted multi-factor fund scorecard — the Screener's Scorecard tab,
    porting the "Dashboard (All Categories)" workbook's model.

    `weights` is an optional JSON object of {parameter_key: weight}; omit it
    to use the workbook's per-category defaults. Whatever arrives is
    renormalized to sum to 1.0 (see scorecard.normalize_weights), because
    two of the sheet's parameters — Recovery Time and % Active Share — are
    not derivable from the MCP surface and are dropped.

    Scoring is pure maths over the cached per-category payload, so changing
    weights re-scores without re-fetching anything.
    """
    try:
        data = await screener.category_scorecard_data(category, window)
        if data.get("error") and not data.get("funds"):
            return {**data, "results": [], "parameters": scorecard.PARAMETERS}

        chosen = scorecard.default_weights_for(category)
        if weights:
            try:
                incoming = json.loads(weights)
                if isinstance(incoming, dict):
                    chosen = {k: float(v) for k, v in incoming.items()}
            except (ValueError, TypeError) as exc:
                return {
                    "results": [],
                    "error": f"Could not read the weights parameter: {exc}",
                }

        normalized, raw_total = scorecard.normalize_weights(chosen)
        results = scorecard.score_funds(data["funds"], chosen)

        return {
            "category": data["category"],
            "window": data["window"],
            "as_of": data.get("as_of"),
            "risk_free_rate_pct": data.get("risk_free_rate_pct"),
            "benchmark_ticker": data.get("benchmark_ticker"),
            "benchmark_name": data.get("benchmark_name"),
            "benchmark_std_dev_pct": data.get("benchmark_std_dev_pct"),
            "benchmark_cagr_pct": data.get("benchmark_cagr_pct"),
            "count": len(results),
            "results": results,
            "parameters": scorecard.PARAMETERS,
            "groups": scorecard.GROUPS,
            "weights": chosen,
            "normalized_weights": normalized,
            "raw_weight_total": raw_total,
            "dropped_parameters": scorecard.DROPPED_PARAMETERS,
        }
    except Exception as exc:  # noqa: BLE001
        return {"results": [], "error": str(exc)}


@app.get("/screener/scorecard-defaults")
async def screener_scorecard_defaults(category: str) -> dict:
    """The workbook's default weights for one category — used to reset the sliders."""
    return {
        "category": category,
        "weights": scorecard.default_weights_for(category),
        "parameters": scorecard.PARAMETERS,
        "groups": scorecard.GROUPS,
        "dropped_parameters": scorecard.DROPPED_PARAMETERS,
    }


@app.get("/screener/data-status")
async def screener_data_status() -> dict:
    """Snapshot freshness, shown as a footnote under the Screener tables."""
    try:
        return await screener.data_status()
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}


@app.get("/mcp-status")
async def mcp_status() -> dict:
    """Connection state for the frontend's "Connect to MCP" button/badge."""
    return agent_session.get_status()


@app.post("/mcp-connect")
async def mcp_connect() -> dict:
    """
    (Re)trigger MCP connection + tool discovery on demand, so the user can
    click "Connect to MCP" instead of needing a terminal. Returns
    immediately with state "connecting"; the frontend polls /mcp-status
    for the outcome. On first-ever connect (or after the cached token
    expires) this opens a browser on the machine running this backend for
    the OAuth consent step — see mcp_oauth.py.
    """
    status = agent_session.get_status()
    if status["state"] == "connecting":
        return status
    if status["state"] == "connected":
        return status

    def _run():
        agent_session.warmup(force=True)

    threading.Thread(target=_run, daemon=True).start()
    return {"state": "connecting", "error": None}


def _latest_user_message(input_data: RunAgentInput) -> str:
    """Pull the most recent user message text out of the AG-UI run input."""
    for msg in reversed(input_data.messages or []):
        role = getattr(msg, "role", None)
        if role == "user":
            content = getattr(msg, "content", None)
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                parts = []
                for part in content:
                    text = getattr(part, "text", None) or (
                        part.get("text") if isinstance(part, dict) else None
                    )
                    if text:
                        parts.append(text)
                return "".join(parts)
    return ""


def _context_block(input_data: RunAgentInput) -> str:
    """
    Render AG-UI `context` entries as a prompt preamble.

    CopilotKit's `useAgentContext` (v2) publishes page context through this
    channel as {description, value} pairs — e.g. the funds selected in the
    Screener. Without this the entries arrive and are silently dropped.
    """
    entries = input_data.context or []
    if not entries:
        return ""
    lines = [f"{c.description}:\n{c.value}" for c in entries if c.value]
    if not lines:
        return ""
    body = "\n\n".join(lines)
    return (
        "<page_context>\n"
        "Context from the page the user is viewing. Use these figures "
        "directly rather than re-fetching them.\n\n"
        f"{body}\n"
        "</page_context>\n\n"
    )


def _iter_chunks(text: str, size: int = _CHUNK_SIZE):
    for i in range(0, len(text), size):
        yield text[i : i + size]


@app.post("/")
async def agent_endpoint(input_data: RunAgentInput, request: Request):
    encoder = EventEncoder(accept=request.headers.get("accept"))
    # A client that sends no thread_id gets a fresh one per request, which
    # means no conversation memory — worth seeing in the log rather than
    # silently losing history.
    if not input_data.thread_id:
        print("NOTE: request arrived without a thread_id — this turn will not "
              "see prior messages.")
    thread_id = input_data.thread_id or str(uuid.uuid4())
    run_id = input_data.run_id or str(uuid.uuid4())
    message_id = str(uuid.uuid4())

    async def event_generator():
        yield encoder.encode(
            RunStartedEvent(
                type=EventType.RUN_STARTED,
                thread_id=thread_id,
                run_id=run_id,
            )
        )

        # Live progress: each tool call the agent makes is pushed through
        # `queue` by agent_session.ProgressCallback and streamed to the UI as
        # agent state ({"progress": {...}}), so the user sees the steps while
        # the agent works instead of a bare "Thinking...".
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()
        steps: list[dict] = []
        plan: list[dict] = []
        t0 = time.time()
        # Deep research toggle (frontend <CopilotKit properties>), forwarded
        # by AG-UI as forwardedProps.
        fwd = input_data.forwarded_props if isinstance(input_data.forwarded_props, dict) else {}
        deep = str(fwd.get("research_mode", "")).lower() == "deep"

        def progress(event: dict) -> None:  # may run in a worker thread
            loop.call_soon_threadsafe(queue.put_nowait, event)

        def apply(event: dict) -> None:
            if event["type"] == "plan":
                plan[:] = event["todos"]
                return
            if event["type"] == "start":
                steps.append({"id": event["id"], "tool": event["tool"],
                              "args": event["args"], "status": "running"})
                return
            for st in steps:
                if st["id"] == event["id"]:
                    st["status"] = "done" if event["ok"] else "error"
                    st["ms"] = event["ms"]
                    if event.get("error"):
                        st["error"] = event["error"]

        def progress_snapshot(running: bool, answer_id: str | None = None):
            return encoder.encode(StateSnapshotEvent(
                type=EventType.STATE_SNAPSHOT,
                snapshot={"progress": {
                    "run_id": run_id,
                    "running": running,
                    "message_id": answer_id,
                    "elapsed_ms": int((time.time() - t0) * 1000),
                    "steps": steps,
                    "plan": plan,
                    "mode": "deep" if deep else "standard",
                }},
            ))

        try:
            user_text = _latest_user_message(input_data)

            if user_text.strip():
                prompt = _context_block(input_data) + (
                    f"[Deep research] {user_text}" if deep else user_text
                )
                yield progress_snapshot(True)
                task = asyncio.create_task(agent_session.run_query(
                    prompt, thread_id, question=user_text, progress=progress
                ))
                while True:
                    getter = asyncio.ensure_future(queue.get())
                    done, _ = await asyncio.wait(
                        {task, getter}, return_when=asyncio.FIRST_COMPLETED
                    )
                    if getter in done:
                        apply(getter.result())
                        while not queue.empty():
                            apply(queue.get_nowait())
                        yield progress_snapshot(True)
                    else:
                        getter.cancel()
                    if task in done:
                        break
                while not queue.empty():
                    apply(queue.get_nowait())
                response_text = task.result()  # re-raises an agent failure
            else:
                response_text = "Ask me something and I'll use my tools to help."

            # Pull an explicit ```chart``` block out of the answer (preferred,
            # deterministic) and remove it from the text shown to the user.
            viz_spec, response_text = viz.split_chart_block(response_text or "")

            yield encoder.encode(
                TextMessageStartEvent(
                    type=EventType.TEXT_MESSAGE_START,
                    message_id=message_id,
                    role="assistant",
                )
            )
            for chunk in _iter_chunks(response_text or ""):
                yield encoder.encode(
                    TextMessageContentEvent(
                        type=EventType.TEXT_MESSAGE_CONTENT,
                        message_id=message_id,
                        delta=chunk,
                    )
                )
            yield encoder.encode(
                TextMessageEndEvent(
                    type=EventType.TEXT_MESSAGE_END,
                    message_id=message_id,
                )
            )

            # Steps stay attached to this answer (collapsed "Used N tools").
            # Sent now, not after the chart: building a chart can take a
            # further LLM call, and the answer is already on screen.
            yield progress_snapshot(False, message_id)

            # --- Generative UI: chart any time-series / tabular data ---
            # If the agent didn't emit an explicit chart block, fall back to
            # parsing a markdown table, then to the shared LLM structuring prose.
            if viz_spec is None:
                try:
                    viz_spec = await anyio.to_thread.run_sync(
                        viz.build_viz_spec, response_text or "", agent_session.get_llm()
                    )
                except Exception:  # noqa: BLE001 - charting must never break the chat
                    viz_spec = None

            if viz_spec:
                # Saved with the turn, so the chat list redraws it on reopen.
                trajectory_memory.attach_chart(thread_id, viz_spec)
                tool_call_id = str(uuid.uuid4())
                yield encoder.encode(
                    ToolCallStartEvent(
                        type=EventType.TOOL_CALL_START,
                        tool_call_id=tool_call_id,
                        tool_call_name="render_visualization",
                        parent_message_id=message_id,
                    )
                )
                yield encoder.encode(
                    ToolCallArgsEvent(
                        type=EventType.TOOL_CALL_ARGS,
                        tool_call_id=tool_call_id,
                        delta=json.dumps(viz_spec),
                    )
                )
                yield encoder.encode(
                    ToolCallEndEvent(
                        type=EventType.TOOL_CALL_END,
                        tool_call_id=tool_call_id,
                    )
                )

            yield encoder.encode(
                RunFinishedEvent(
                    type=EventType.RUN_FINISHED,
                    thread_id=thread_id,
                    run_id=run_id,
                )
            )

        except Exception as exc:  # noqa: BLE001 - surface any failure to the UI
            import traceback

            traceback.print_exc()
            text = str(exc)
            if "rate limit" in text.lower() or "429" in text:
                reason = ("Azure OpenAI rate limit reached (too many tokens per minute) - "
                          "deep research uses a lot of tokens. Wait a minute and ask again.")
            else:
                reason = f"{type(exc).__name__}: {text[:300]}"
            # Shown in the chat as an answer (not a silent run error), and the
            # live progress is closed so the UI doesn't stay on "Working...".
            yield progress_snapshot(False)
            err_id = str(uuid.uuid4())
            yield encoder.encode(TextMessageStartEvent(
                type=EventType.TEXT_MESSAGE_START, message_id=err_id, role="assistant"))
            yield encoder.encode(TextMessageContentEvent(
                type=EventType.TEXT_MESSAGE_CONTENT, message_id=err_id,
                delta=f"**I couldn't finish this answer.** {reason}"))
            yield encoder.encode(TextMessageEndEvent(
                type=EventType.TEXT_MESSAGE_END, message_id=err_id))
            yield encoder.encode(RunFinishedEvent(
                type=EventType.RUN_FINISHED, thread_id=thread_id, run_id=run_id))

    return StreamingResponse(
        event_generator(),
        media_type=encoder.get_content_type(),
    )
