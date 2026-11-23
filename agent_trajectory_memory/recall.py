"""
Pieces shared by mcp_chat.py (REPL) and Test_backend/trajectory_memory.py (server):
recall tools the agent can call, the memory prompt, and REPL commands.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime

from langchain_core.tools import tool

from trajectory_store import TrajectoryStore

TURN = "__user_turn__"  # pseudo-tool name used to log each question + final answer


def fmt_ts(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M:%S")


def new_session_id() -> str:
    return f"s-{datetime.now():%m%d-%H%M}-{uuid.uuid4().hex[:4]}"


MEMORY_RULES = f"""
## Your memory
You have a memory of your own past actions, stored as a graph across this and
previous sessions. Each user message may start with a <memory> block listing
this session's recent user questions (tool name {TURN}) and tool calls.
- Use the recall_* tools whenever the user refers to earlier work
  ("earlier", "last time", "that fund", "what did I ask", "again"), or before
  re-running a tool call you may already have made.
- If memory shows you already have a result, reuse it and say so.
- When stating a number from earlier work, it must appear in the memory text or
  in a recall_* result. If a result is marked TRUNCATED, call
  recall_step_result with its step id first. Never fill in a figure from
  examples or general knowledge.
- Users often say "we found" / "earlier" about a PREVIOUS chat. If the current
  session has nothing relevant, check recall_previous_sessions (and
  recall_about for any named fund) before concluding you don't recall it.
- Never invent past actions. If memory has nothing, say you don't recall it.
"""


def wrap_with_context(store: TrajectoryStore, session: str, question: str, n: int = 12) -> str:
    return f"<memory>\n{store.context_block(session, n=n)}\n</memory>\n\n{question}"


def _clean_q(q: str | None, limit: int | None = 300) -> str:
    """Drop prompt wrappers that rows recorded by the (since removed) CCL path carry."""
    q = q or ""
    if "[Current Query" in q:
        q = q.rsplit("]", 1)[-1] if q.rstrip().endswith("]") else q.split("[Current Query", 1)[1].split("]", 1)[-1]
    elif q.startswith("Answer using the MCP tools") and "\nQuestion: " in q:
        q = q.split("\nQuestion: ", 1)[1]
    q = q.strip()
    return q if limit is None else q[:limit]


def _rows(rows):
    return [{**r, "ts": fmt_ts(r["ts"])} for r in rows]


def build_recall_tools(store: TrajectoryStore, session):
    """`session` is a dict with a "session" key (REPL; /new switches it) or a
    zero-arg callable returning the current session id (server: reads a
    ContextVar, so concurrent requests on different threads stay separate).
    It is read at call time, never captured."""
    cur = session if callable(session) else (lambda: session["session"])

    def previous_sessions(limit: int, with_answers: bool) -> list[dict]:
        out = []
        for b in store.budget():
            if b["session"] == cur():
                continue
            turns = [r for r in reversed(store.latest_steps(b["session"], 50)) if r["tool"] == TURN]
            if not turns:
                continue
            if with_answers:
                items = [{"q": _clean_q(json.loads(r["args"]).get("question")),
                          "a": (r["result"] or "")[:500]} for r in turns]
                out.append({"session": b["session"], "last_active": fmt_ts(b["last_ts"]),
                            "turns_oldest_first": items})
            else:
                out.append({"session": b["session"], "last_active": fmt_ts(b["last_ts"]),
                            "steps": b["steps"],
                            "questions_oldest_first": [_clean_q(json.loads(r["args"]).get("question"))
                                                       for r in turns]})
            if len(out) >= limit:
                break
        return out

    @tool
    def recall_recent_steps(n: int = 10) -> str:
        """List my last n actions in the CURRENT session (user questions and tool calls), newest first.
        If the current session is new/empty, also returns the most recent previous sessions."""
        rows = store.latest_steps(cur(), n)
        if rows:
            return json.dumps(_rows(rows), default=str)
        # New chat: "what did we find" almost always means an earlier chat.
        # Return those deterministically rather than relying on a 2nd call.
        prev = previous_sessions(limit=3, with_answers=True)
        return json.dumps({
            "current_session": "empty - this is a new chat",
            "previous_sessions_newest_first": prev or "none",
            "note": "Answer from previous_sessions if relevant; say which chat/time it was from.",
        }, default=str)

    @tool
    def recall_previous_sessions(limit: int = 5) -> str:
        """List earlier sessions with the questions asked in each. Use for 'last time' / 'yesterday'."""
        out = previous_sessions(limit, with_answers=False)
        return json.dumps(out) if out else "No previous sessions."

    @tool
    def recall_session_steps(session_id: str, n: int = 20) -> str:
        """Show the actions (questions, tool calls, results) of a specific earlier session, oldest first."""
        rows = store.latest_steps(session_id, n)
        return json.dumps(_rows(list(reversed(rows))), default=str) if rows else "Nothing."

    @tool
    def recall_about(kind: str, name: str) -> str:
        """Everything I did in ANY session about one entity. kind is one of 'Fund', 'Scheme',
        'Category', 'Index'; name is as it appeared in tool args (fund name, scheme code,
        category name, index ticker)."""
        rows = store.entity_history(kind, name)
        return json.dumps(_rows(rows), default=str) if rows else "Nothing recorded."

    @tool
    def recall_failures() -> str:
        """Tool calls that failed in the current session and whether a retry recovered."""
        rows = store.failures(cur())
        return json.dumps(rows, default=str) if rows else "No failures."

    @tool
    def recall_prior_result(tool_name: str, args_json: str, max_age_hours: float = 24) -> str:
        """Check if I already ran this exact tool call (any session) within max_age_hours.
        args_json must be the exact JSON object of arguments."""
        try:
            args = json.loads(args_json)
        except json.JSONDecodeError:
            return "args_json is not valid JSON."
        hit = store.find_prior_result(tool_name, args, int(max_age_hours * 3600 * 1000))
        return json.dumps({**hit, "ts": fmt_ts(hit["ts"])}) if hit else "Not run before in that window."

    @tool
    def recall_step_result(step_id: str) -> str:
        """Full stored result of one past step, by its id (e.g. 'mcp-mon-4'), from any session."""
        hit = store.step_result(step_id)
        return json.dumps({**hit, "ts": fmt_ts(hit["ts"])}, default=str) if hit else "No such step."

    return [recall_recent_steps, recall_previous_sessions, recall_session_steps,
            recall_about, recall_failures, recall_prior_result, recall_step_result]


def print_steps(store: TrajectoryStore, session: str):
    rows = list(reversed(store.latest_steps(session, 100)))
    if not rows:
        print("  (empty)")
    for r in rows:
        mark = "ok " if r["ok"] else "ERR"
        label = "USER" if r["tool"] == TURN else r["tool"]
        args = json.loads(r["args"])
        argtxt = args.get("question") if r["tool"] == TURN else r["args"]
        print(f"  #{r['seq']:<3} {fmt_ts(r['ts'])} {mark} {label}: {str(argtxt)[:110]}")


def handle_command(cmd: str, store: TrajectoryStore, state: dict) -> bool:
    """Handle /steps /sessions /new. Returns True if `cmd` was a command."""
    if cmd == "/steps":
        print_steps(store, state["session"])
    elif cmd == "/sessions":
        for b in store.budget():
            print(f"  {b['session']}: {b['steps']} steps, last {fmt_ts(b['last_ts'])}")
    elif cmd == "/new":
        state["session"] = new_session_id()
        store.start_session(state["session"])
        print(f"[session] {state['session']}")
    else:
        return False
    return True
