"""
LangChain callback that writes every tool call into the TrajectoryStore.

Works for local @tool functions and for MCP tools loaded through
langchain_mcp_adapters (they are ordinary LangChain tools). Attach it once:

    hook = TrajectoryCallback(store)
    await agent.ainvoke(inputs, config={"configurable": {"thread_id": tid},
                                        "callbacks": [hook]})

The session id is taken from the run metadata (`thread_id`, which LangGraph
copies from `configurable`), or from `default_session` if given.
"""
from __future__ import annotations

import ast
import json
import time
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler

from trajectory_store import Entity, TrajectoryStore

# Tool argument name -> entity kind. Covers the fund-analyst tools in main.py
# and the mf-mcp server's tools (scheme_codes, fund_names, tickers, ...).
# List-valued args produce one entity per element.
DEFAULT_ENTITY_ARGS = {
    "fund_name": "Fund",
    "fund_names": "Fund",
    "fund": "Fund",
    "scheme_code": "Scheme",
    "scheme_codes": "Scheme",
    "category": "Category",
    "benchmark": "Index",
    "benchmark_ticker": "Index",
    "tickers": "Index",
}

# Tools whose results are candidate lists (search hits, category listings):
# the funds in them are not what the step was about, so no ABOUT links are
# made from their results (arguments, e.g. a category, still count).
NO_RESULT_ENTITY_TOOLS = {"search_funds", "list_funds_in_category", "list_funds_with_holdings",
                          "list_categories", "list_indices"}

# deepagents' built-in planning / virtual-filesystem tools: not domain work.
DEEPAGENT_INTERNAL_TOOLS = {"write_todos", "ls", "read_file", "write_file", "edit_file",
                            "glob", "grep", "execute"}

# Tools that run a sub-agent. Recorded as a step (timestamped at its START, so
# it sorts before the work it delegated) with a SPAWNED edge to every step the
# sub-agent made, found by walking LangChain's run tree (parent_run_id).
SUBAGENT_TOOLS = {"task"}


def _parse_args(input_str: str, inputs: dict | None) -> dict:
    if inputs:
        return dict(inputs)
    for loader in (json.loads, ast.literal_eval):
        try:
            v = loader(input_str)
            return v if isinstance(v, dict) else {"input": v}
        except Exception:
            pass
    return {"input": input_str}


# Keys inside a JSON tool result that identify an entity (mf-mcp results carry
# scheme_code + scheme_name, so a call made with only a code still gets linked
# to the fund's name).
DEFAULT_RESULT_ENTITY_KEYS = {
    "scheme_code": "Scheme",
    "scheme_name": "Fund",
    "fund_name": "Fund",
}
MAX_RESULT_RECORDS = 5  # a 50-row search/listing result is not "about" all 50 funds


def _records(obj: Any, keys: set[str], out: list[dict]) -> None:
    if isinstance(obj, dict):
        if keys & obj.keys():
            out.append(obj)
        for v in obj.values():
            _records(v, keys, out)
    elif isinstance(obj, list):
        for v in obj:
            _records(v, keys, out)


def _output_text(output: Any) -> str:
    """Tool output -> text. MCP tools return ToolMessages whose content is a
    list of content blocks ([{"type": "text", "text": ...}, ...])."""
    if output is None:
        return ""
    # deepagents' `task` returns Command(update={"messages": [ToolMessage]}).
    update = getattr(output, "update", None)
    if isinstance(update, dict) and update.get("messages"):
        output = update["messages"][-1]
    content = getattr(output, "content", output)
    if isinstance(content, list):
        parts = []
        for b in content:
            if isinstance(b, dict):
                parts.append(str(b.get("text", b)))
            else:
                parts.append(str(getattr(b, "text", b)))
        return "\n".join(parts)
    return str(content)


class TrajectoryCallback(BaseCallbackHandler):
    # Run on the caller's thread/event loop, in order. Otherwise LangChain
    # runs sync handlers of async runs in a thread pool, and on_tool_end can
    # race ahead of on_tool_start. Store writes are local and fast.
    run_inline = True

    def __init__(self, store: TrajectoryStore, default_session: str | None = None,
                 entity_args: dict[str, str] | None = None,
                 ignore_tools: set[str] | None = None,
                 result_entity_keys: dict[str, str] | None = None):
        self.store = store
        self.default_session = default_session
        self.entity_args = entity_args or DEFAULT_ENTITY_ARGS
        self.result_entity_keys = result_entity_keys or DEFAULT_RESULT_ENTITY_KEYS
        self.ignore_tools = ignore_tools or set()
        self._pending: dict[UUID, dict] = {}
        self._parent: dict[UUID, UUID | None] = {}  # live runs only (chains + tools)

    # Run-tree bookkeeping, so a sub-agent's tool calls can be tied to the
    # `task` call that started them. Entries are dropped when the run ends.
    def on_chain_start(self, serialized: Any, inputs: Any, *, run_id: UUID,
                       parent_run_id: UUID | None = None, **kw: Any):
        self._parent[run_id] = parent_run_id

    def on_chain_end(self, outputs: Any, *, run_id: UUID, **kw: Any):
        self._parent.pop(run_id, None)

    def on_chain_error(self, error: BaseException, *, run_id: UUID, **kw: Any):
        self._parent.pop(run_id, None)

    def _enclosing_task(self, run_id: UUID | None) -> UUID | None:
        hops = 0
        while run_id is not None and hops < 200:
            p = self._pending.get(run_id)
            if p is not None and p["tool"] in SUBAGENT_TOOLS:
                return run_id
            run_id = self._parent.get(run_id)
            hops += 1
        return None

    def _session(self, metadata: dict | None) -> str:
        md = metadata or {}
        return md.get("thread_id") or self.default_session or "default"

    def _entities(self, args: dict) -> list[Entity]:
        out = []
        for k, kind in self.entity_args.items():
            v = args.get(k)
            values = v if isinstance(v, (list, tuple)) else [v]
            for x in values:
                if isinstance(x, (str, int)) and str(x).strip():
                    out.append(Entity(kind, str(x)))
        return out

    def _result_entities(self, text: str) -> list[Entity]:
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            return []
        recs: list[dict] = []
        _records(data, set(self.result_entity_keys), recs)
        if not recs or len(recs) > MAX_RESULT_RECORDS:
            return []
        out = []
        for r in recs:
            for k, kind in self.result_entity_keys.items():
                v = r.get(k)
                if isinstance(v, (str, int)) and str(v).strip():
                    out.append(Entity(kind, str(v)))
        return out

    def on_tool_start(self, serialized: dict, input_str: str, *, run_id: UUID,
                      parent_run_id: UUID | None = None,
                      metadata: dict | None = None, inputs: dict | None = None, **kw: Any):
        self._parent[run_id] = parent_run_id
        name = (serialized or {}).get("name") or kw.get("name") or "unknown"
        if name in self.ignore_tools:
            return
        args = _parse_args(input_str, inputs)
        args.pop("runtime", None)  # injected ToolRuntime, not a real argument
        self._pending[run_id] = {
            "session": self._session(metadata),
            "tool": name,
            "args": args,
            "t0": time.time(),
            "task": self._enclosing_task(parent_run_id),
            "children": [],
        }

    def _finish(self, run_id: UUID, ok: bool, output: Any = None, error: str | None = None):
        self._parent.pop(run_id, None)
        p = self._pending.pop(run_id, None)
        if p is None:
            return
        text = _output_text(output)
        is_task = p["tool"] in SUBAGENT_TOOLS
        step_id = self.store.record_step(
            p["session"], p["tool"], p["args"],
            ok=ok, result=text if ok else None, error=error,
            # Rough count of tokens this result adds to the context window (chars/4).
            tokens=len(text) // 4,
            duration_ms=int((time.time() - p["t0"]) * 1000),
            entities=self._entities(p["args"]) + (
                self._result_entities(text) if ok and p["tool"] not in NO_RESULT_ENTITY_TOOLS else []),
            # A task sorts at its start, before the steps it spawned.
            ts=int(p["t0"] * 1000) if is_task else None,
        )
        if is_task and p["children"]:
            self.store.link_spawned(step_id, p["children"])
        parent = self._pending.get(p["task"]) if p["task"] else None
        if parent is not None:
            parent["children"].append(step_id)

    def on_tool_end(self, output: Any, *, run_id: UUID, **kw: Any):
        self._finish(run_id, ok=True, output=output)

    def on_tool_error(self, error: BaseException, *, run_id: UUID, **kw: Any):
        self._finish(run_id, ok=False, error=f"{type(error).__name__}: {error}")
