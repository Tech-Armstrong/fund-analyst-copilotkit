"""
Agent session manager for the deep-agent AG-UI server.

Builds the deep agent (Azure OpenAI model + remote MCP tools, per main.py)
exactly ONCE per process and reuses it for every request. Per-thread chat
history comes from main.py's MemorySaver (keyed by thread_id); cross-session
recall and restart recovery come from trajectory_memory.py.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable, Optional
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler

import trajectory_memory
from main import build_agent, build_model

_agent = None
_model = None  # shared AzureChatOpenAI, reused for viz.py's chart-extraction fallback
_load_lock = threading.Lock()
_load_error: Optional[str] = None
_connecting = False  # true while a warmup/connect attempt is in flight


def get_status() -> dict:
    """Snapshot of the MCP/agent connection state, for a frontend status check."""
    if _agent is not None:
        state = "connected"
    elif _connecting:
        state = "connecting"
    elif _load_error is not None:
        state = "error"
    else:
        state = "not_connected"
    import main as _main

    try:
        raw = _main.MCP_SERVER_NAME or _main.mcp_server_fallback_name()
    except Exception:  # noqa: BLE001
        raw = None
    # `server` is the display name the UI shows; `server_id` is what the
    # server calls itself.
    return {"state": state, "error": _load_error,
            "server": _main.mcp_display_name(raw), "server_id": raw}


def warmup(force: bool = False) -> Optional[str]:
    """
    Build the deep agent (model + MCP tool discovery) so the first user
    request doesn't pay that cost — and so the OAuth browser prompt (when
    needed) happens on an explicit connect, not mid-chat. Returns an error
    string on failure, else None.

    `force=True` clears a prior failure and retries — used when the user
    clicks "Connect to MCP" again after fixing something (e.g. completing
    the browser consent step that an earlier attempt was waiting on).
    """
    global _agent, _model, _load_error, _connecting

    if not force and (_agent is not None or _load_error is not None):
        return _load_error

    with _load_lock:
        if not force and (_agent is not None or _load_error is not None):
            return _load_error
        if _agent is not None:
            return None
        _connecting = True
        _load_error = None
        try:
            import asyncio

            _model = build_model()
            trajectory_memory.init()  # no-op if disabled; never raises
            extra_tools, extra_prompt = trajectory_memory.agent_extras()
            _agent = asyncio.run(build_agent(extra_tools, extra_prompt))
        except Exception:
            import traceback

            _load_error = traceback.format_exc()
        finally:
            _connecting = False
    return _load_error


# deepagents' own planning / scratch-file tools: not worth showing the user.
_HIDDEN_TOOLS = {"write_todos", "ls", "read_file", "write_file", "edit_file", "glob", "grep", "execute"}


def _short_args(input_str: str, inputs: dict | None) -> dict:
    """Tool args, trimmed for display (long values cut, lists summarised)."""
    args = dict(inputs) if inputs else None
    if args is None:
        try:
            v = json.loads(input_str)
            args = v if isinstance(v, dict) else {"input": v}
        except (TypeError, ValueError):
            args = {"input": input_str}
    out: dict = {}
    for k, v in args.items():
        if k == "runtime":
            continue
        if isinstance(v, (list, tuple)):
            out[k] = [str(x)[:60] for x in v[:6]] + ([f"+{len(v) - 6} more"] if len(v) > 6 else [])
        else:
            out[k] = str(v)[:160]
    return out


class ProgressCallback(BaseCallbackHandler):
    """Reports each tool call's start / end to `emit` as it happens, so the
    UI can show live progress. `emit` must be thread-safe (sync tools run in
    worker threads)."""

    run_inline = True

    def __init__(self, emit: Callable[[dict], None]):
        self.emit = emit
        self._t0: dict[UUID, float] = {}

    def on_tool_start(self, serialized: dict, input_str: str, *, run_id: UUID,
                      inputs: dict | None = None, **kw: Any):
        name = (serialized or {}).get("name") or kw.get("name") or "tool"
        if name == "write_todos":
            # The agent's (or research subagent's) plan: shown as a checklist.
            todos = (inputs or {}).get("todos")
            if todos is None:
                try:
                    todos = json.loads(input_str).get("todos")
                except (TypeError, ValueError, AttributeError):
                    todos = None
            if isinstance(todos, list):
                self.emit({"type": "plan", "todos": [
                    {"content": str(t.get("content", ""))[:200], "status": str(t.get("status", "pending"))}
                    for t in todos if isinstance(t, dict)
                ]})
            return
        if name in _HIDDEN_TOOLS:
            return
        self._t0[run_id] = time.time()
        self.emit({"type": "start", "id": str(run_id), "tool": name,
                   "args": _short_args(input_str, inputs)})

    def _end(self, run_id: UUID, ok: bool, error: str | None = None):
        t0 = self._t0.pop(run_id, None)
        if t0 is None:
            return
        self.emit({"type": "end", "id": str(run_id), "ok": ok, "error": error,
                   "ms": int((time.time() - t0) * 1000)})

    def on_tool_end(self, output: Any, *, run_id: UUID, **kw: Any):
        self._end(run_id, True)

    def on_tool_error(self, error: BaseException, *, run_id: UUID, **kw: Any):
        self._end(run_id, False, f"{type(error).__name__}: {error}"[:200])


def _research_report(msgs: list) -> str | None:
    """This turn's finished report from the research subagent, if one ran."""
    from main import RESEARCHER_NAME

    last_human = max((i for i, m in enumerate(msgs) if getattr(m, "type", "") == "human"), default=0)
    turn = msgs[last_human:]
    research_ids = {
        tc.get("id")
        for m in turn
        for tc in (getattr(m, "tool_calls", None) or [])
        if tc.get("name") == "task" and (tc.get("args") or {}).get("subagent_type") == RESEARCHER_NAME
    }
    report = None
    for m in turn:
        if getattr(m, "type", "") == "tool" and getattr(m, "tool_call_id", None) in research_ids:
            c = m.content
            text = c if isinstance(c, str) else "".join(
                (b.get("text", "") if isinstance(b, dict) else str(b)) for b in c)
            if "## Summary" in text or "## Data" in text:
                report = text.strip()
    return report


async def run_query(user_text: str, thread_id: str | None = None,
                    question: str | None = None,
                    progress: Callable[[dict], None] | None = None) -> str:
    """
    Run one query against the shared deep agent, return its final text.

    `thread_id` selects the conversation the agent appends to. The agent is
    built with a `MemorySaver` checkpointer (see main.py), so passing the
    same id across turns gives the agent the prior messages — and its own
    earlier tool results — rather than a fresh single-message context.

    Omitting it falls back to a single shared thread, which keeps the old
    behaviour for any caller that has no id to give.

    `question` is the bare user question, recorded in trajectory memory in
    place of `user_text` (which may carry a large <page_context> preamble).

    `progress`, if given, is called with {"type": "start"|"end", ...} for each
    tool call as it happens (see ProgressCallback).
    """
    question = question if question is not None else user_text
    if _agent is None:
        err = warmup()
        if err:
            raise RuntimeError(f"Deep agent failed to initialize:\n{err}")

    thread_id = thread_id or "default"
    # Trajectory memory: records every tool call of this turn into the graph
    # and binds the thread for the recall_* tools (no-op when disabled).
    started = int(time.time() * 1000)
    prompt, extra_config = trajectory_memory.prepare(thread_id, user_text)
    if progress is not None:
        extra_config = {**extra_config,
                        "callbacks": [*extra_config.get("callbacks", []), ProgressCallback(progress)]}
    try:
        result = await _agent.ainvoke(
            {"messages": [{"role": "user", "content": prompt}]},
            config={"configurable": {"thread_id": thread_id}, **extra_config},
        )
    except Exception as e:
        trajectory_memory.record_turn(thread_id, question, "", started,
                                      error=f"{type(e).__name__}: {e}")
        raise
    msgs = result["messages"]
    content = str(getattr(msgs[-1], "content", msgs[-1]))
    report = _research_report(msgs)
    if report:
        # The research subagent's report, verbatim: the main agent tends to
        # re-summarise it even when told not to.
        content = report
    # This turn's tool calls (history holds earlier turns too), for the log.
    last_human = max((i for i, m in enumerate(msgs) if getattr(m, "type", "") == "human"), default=0)
    called = [tc["name"] for m in msgs[last_human:] for tc in (getattr(m, "tool_calls", None) or [])]
    trajectory_memory.record_turn(thread_id, question, content, started, called=called)
    return content


def get_llm():
    """Return the shared Azure OpenAI model (used by viz.py's chart-extraction
    fallback), or None if the agent hasn't been warmed up / failed to load."""
    return _model
