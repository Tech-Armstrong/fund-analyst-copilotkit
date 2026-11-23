"""
Trajectory memory for the Test_backend deep agent.

Thin glue around ../agent_trajectory_memory (an embedded relate graph of every
tool call the agent makes, per thread). What it adds on top of the existing
MemorySaver chat history:

  * recall_* tools: the agent can look up earlier SESSIONS (other thread_ids),
    everything done about a fund/scheme/index, past failures, full results.
  * survives restarts: MemorySaver is in-process; the graph is a file. On the
    first turn a thread gets after a restart, its recorded steps are
    prepended to the prompt so the agent is not amnesic mid-conversation.

Env:
  TRAJECTORY_MEMORY=0     disable entirely (agent is exactly the MCP-only agent)
  TRAJECTORY_DB=path      graph file (default: Test_backend/agent_memory.rl)

relate allows ONE open connection per .rl file per process, so run uvicorn
with a single worker (the default) while this is on.
"""
from __future__ import annotations

import contextvars
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "agent_trajectory_memory"))

ENABLED = os.environ.get("TRAJECTORY_MEMORY", "1").strip().lower() not in {"0", "false", "no", "off"}
DB_PATH = os.environ.get("TRAJECTORY_DB") or str(HERE / "agent_memory.rl")

# Current request's thread id. Recall tools read it at call time, so
# concurrent requests on different threads never see each other's session.
_current_thread: contextvars.ContextVar[str] = contextvars.ContextVar("trajectory_thread", default="default")

_store = None
_hook = None
_recall_tools: list = []
_init_error: str | None = None
_threads_seen: set[str] = set()  # threads that already had a turn in THIS process
_last_turn_step: dict[str, str] = {}  # thread -> step id of its latest recorded turn


def log(msg: str) -> None:
    print(f"[memory] {msg}", flush=True)


def init() -> None:
    """Open the graph and build the recall tools. Never raises: on failure the
    agent simply runs without memory and /memory/status reports why."""
    global _store, _hook, _recall_tools, _init_error
    if not ENABLED or _store is not None:
        return
    try:
        from langchain_hook import DEEPAGENT_INTERNAL_TOOLS, TrajectoryCallback
        from recall import build_recall_tools
        from trajectory_store import TrajectoryStore

        _store = TrajectoryStore(DB_PATH)
        from langchain_hook import NO_RESULT_ENTITY_TOOLS

        fixed = _store.migrate_entities(NO_RESULT_ENTITY_TOOLS)  # idempotent
        if any(fixed.values()):
            log(f"entity clean-up: {fixed}")
        _recall_tools = build_recall_tools(_store, _current_thread.get)
        _hook = TrajectoryCallback(
            _store, ignore_tools={t.name for t in _recall_tools} | DEEPAGENT_INTERNAL_TOOLS)
        n = sum(b["steps"] for b in _store.budget())
        log(f"enabled - db {DB_PATH} ({n} steps on record)")
    except Exception as e:  # noqa: BLE001
        import traceback
        _init_error = traceback.format_exc()
        _store = None
        log(f"DISABLED - failed to open {DB_PATH}: {type(e).__name__}: {e}")


def active() -> bool:
    return _store is not None


def agent_extras() -> tuple[list, str]:
    """(extra_tools, extra_system_prompt) for main.build_agent."""
    if not active():
        return [], ""
    from recall import MEMORY_RULES
    return list(_recall_tools), MEMORY_RULES


def prepare(thread_id: str, prompt: str) -> tuple[str, dict]:
    """Per-turn: bind the thread for recall tools, and return the (maybe
    augmented) prompt plus the extra invoke-config entries."""
    if not active():
        return prompt, {}
    _current_thread.set(thread_id)
    _store.start_session(thread_id)
    if thread_id not in _threads_seen:
        _threads_seen.add(thread_id)
        # First turn for this thread in this process: if the graph knows it
        # (server restarted mid-conversation), give the agent its past steps.
        if _store.latest_steps(thread_id, 1):
            from recall import wrap_with_context
            prompt = wrap_with_context(_store, thread_id, prompt)
            log(f"thread={thread_id} restored context from graph after restart")
    return prompt, {"callbacks": [_hook], "metadata": {"thread_id": thread_id}}


def record_turn(thread_id: str, question: str, answer: str, started_ms: int,
                error: str | None = None, called: list[str] | None = None) -> None:
    if not active():
        return
    from recall import TURN
    try:
        _last_turn_step[thread_id] = _store.record_step(thread_id, TURN, {"question": question},
                           ok=error is None, result=answer if error is None else None,
                           error=error, tokens=len(answer or "") // 4, ts=started_ms,
                           # The whole answer: the chat list reloads it verbatim.
                           result_max_chars=TURN_ANSWER_MAX_CHARS)
        rows = [r for r in _store.latest_steps(thread_id, 50) if r["ts"] >= started_ms and r["tool"] != TURN]
        tools = ", ".join(f"{r['tool']}{'' if r['ok'] else '(ERR)'}" for r in reversed(rows)) or "-"
        recall_names = {t.name for t in _recall_tools}
        recalls = ", ".join(c for c in (called or []) if c in recall_names) or "-"
        dur = (int(time.time() * 1000) - started_ms) / 1000
        status = "OK" if error is None else f"ERROR {error}"
        log(f"thread={thread_id} {status} {dur:.1f}s | tools: {tools} | recall: {recalls}")
    except Exception as e:  # noqa: BLE001 - memory must never break the chat
        log(f"thread={thread_id} FAILED to record turn: {type(e).__name__}: {e}")


# ----------------------------------------------------------------------
# Chats (the UI's chat list). A chat is a thread with recorded user turns.
# Only UUID thread ids are listed: that is what the app generates, so CLI
# sessions and scripted test threads stay out of the user's list (they are
# still in the graph, and still reachable by the recall tools).
# ----------------------------------------------------------------------
TURN_ANSWER_MAX_CHARS = 50_000
_APP_THREAD = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def attach_chart(thread_id: str, spec: dict | None) -> None:
    """Remember the chart shown with the thread's latest turn, so a reopened
    chat redraws it (charts built from tables / by the LLM are not in the
    agent's answer text)."""
    step_id = _last_turn_step.get(thread_id)
    if not active() or not spec or not step_id:
        return
    try:
        _store.set_step_props(step_id, {"chart_json": json.dumps(spec)})
    except Exception as e:  # noqa: BLE001 - memory must never break the chat
        log(f"thread={thread_id} FAILED to save chart: {type(e).__name__}: {e}")


def chats(limit: int = 50) -> list[dict]:
    if not active():
        return []
    from recall import TURN, _clean_q
    out = []
    # Filter BEFORE limiting: CLI/test sessions must not use up the page.
    for r in _store.sessions_with_tool(TURN, limit=100_000):
        if not _APP_THREAD.match(r["session"]):
            continue
        try:
            first_q = json.loads(r["first_args"]).get("question")
        except (TypeError, ValueError):
            first_q = None
        out.append({"thread_id": r["session"], "title": _clean_q(first_q, limit=120) or "Untitled chat",
                    "turns": r["calls"], "created_ms": r["first_ts"], "last_active_ms": r["last_ts"]})
        if len(out) >= limit:
            break
    return out


def chat_turns(thread_id: str) -> list[dict]:
    """[{question, answer, ok, error, ts}] oldest first."""
    if not active():
        return []
    from recall import TURN, _clean_q
    # Tool steps, oldest first, to attach to the turn they belong to: a turn
    # owns the steps from its start until the next turn starts.
    tool_steps = [r for r in reversed(_store.latest_steps(thread_id, 2000)) if r["tool"] != TURN]
    out = []
    for r in _store.session_calls(thread_id, TURN):
        try:
            q = json.loads(r["args"]).get("question")
        except (TypeError, ValueError):
            q = None
        try:
            chart = json.loads(r["chart_json"]) if r.get("chart_json") else None
        except (TypeError, ValueError):
            chart = None
        out.append({"id": r["id"], "question": _clean_q(q, limit=None), "answer": r["result"] or "",
                    "ok": r["ok"], "error": r["error"], "ts": r["ts"], "chart": chart})
    for i, t in enumerate(out):
        end = out[i + 1]["ts"] if i + 1 < len(out) else float("inf")
        steps = []
        for r in tool_steps:
            if t["ts"] <= r["ts"] < end:
                try:
                    args = json.loads(r["args"])
                except (TypeError, ValueError):
                    args = {}
                steps.append({"id": r["id"], "tool": r["tool"], "args": args,
                              "status": "done" if r["ok"] else "error",
                              "ms": r.get("duration_ms")})
        t["steps"] = steps
    return out


def delete_chat(thread_id: str) -> int:
    if not active():
        return 0
    n = _store.delete_session(thread_id)
    _threads_seen.discard(thread_id)
    log(f"thread={thread_id} deleted ({n} steps)")
    return n


def status() -> dict:
    if not ENABLED:
        return {"enabled": False, "reason": "TRAJECTORY_MEMORY=0"}
    if not active():
        return {"enabled": False, "error": _init_error}
    sessions = _store.budget()
    return {"enabled": True, "db": DB_PATH, "sessions": len(sessions),
            "steps": sum(b["steps"] for b in sessions),
            "recall_tools": [t.name for t in _recall_tools]}


def store():
    return _store


def close() -> None:
    global _store
    if _store is not None:
        _store.close()
        _store = None
