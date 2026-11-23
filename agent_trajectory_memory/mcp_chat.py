"""
Interactive recall test for the REAL agent: Test_backend's deep agent with the
remote mf-mcp tools, plus trajectory memory.

The agent is built by Test_backend/main.py's own build_agent() (same model,
same MCP client and OAuth token cache, same system prompt). We only intercept
its create_deep_agent() call to:
  * add the recall_* tools and the memory rules to the system prompt, and
  * (default) drop the MemorySaver checkpointer, so the agent has NO chat
    history and anything it recalls must come from the trajectory graph.

    ..\\.venv\\Scripts\\python mcp_chat.py                    # graph memory only
    ..\\.venv\\Scripts\\python mcp_chat.py --session alice    # named session (persisted in mcp_memory.rl)
    ..\\.venv\\Scripts\\python mcp_chat.py --with-history     # keep MemorySaver too (like production)
    ..\\.venv\\Scripts\\python mcp_chat.py --no-memory        # control: no graph, no history

Commands: /steps /sessions /new /quit
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TEST_BACKEND = os.path.join(os.path.dirname(HERE), "Test_backend")
sys.path.insert(0, HERE)
sys.path.insert(0, TEST_BACKEND)  # so `import main` is Test_backend/main.py

from dotenv import load_dotenv  # noqa: E402

load_dotenv(os.path.join(TEST_BACKEND, ".env"))
os.chdir(TEST_BACKEND)  # main.py resolves .env relative to the cwd

import main as tb_main  # noqa: E402  (Test_backend/main.py)

from langchain_hook import DEEPAGENT_INTERNAL_TOOLS, TrajectoryCallback  # noqa: E402
from recall import (MEMORY_RULES, TURN, build_recall_tools, handle_command,  # noqa: E402
                    new_session_id, wrap_with_context)
from trajectory_store import TrajectoryStore, now_ms  # noqa: E402


async def build(store, state, use_memory: bool, keep_history: bool):
    recall_tools = build_recall_tools(store, state) if use_memory else []
    original = tb_main.create_deep_agent

    def patched(**kw):
        kw["tools"] = list(kw.get("tools") or []) + recall_tools
        if use_memory:
            kw["system_prompt"] = kw.get("system_prompt", "") + "\n" + MEMORY_RULES
        if not keep_history:
            kw.pop("checkpointer", None)
        n_mcp = len(kw["tools"]) - len(recall_tools)
        print(f"[app] deep agent: {n_mcp} MCP tools + {len(recall_tools)} recall tools, "
              f"chat history {'ON' if keep_history else 'OFF'}")
        return original(**kw)

    tb_main.create_deep_agent = patched
    try:
        agent = await tb_main.build_agent()
    finally:
        tb_main.create_deep_agent = original
    return agent, recall_tools


async def main_loop():
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", default=None)
    ap.add_argument("--db", default=os.path.join(HERE, "mcp_memory.rl"))
    ap.add_argument("--no-memory", action="store_true")
    ap.add_argument("--with-history", action="store_true")
    a = ap.parse_args()

    store = TrajectoryStore(a.db)
    state = {"session": a.session or new_session_id()}
    store.start_session(state["session"])

    use_memory = not a.no_memory
    agent, recall_tools = await build(store, state, use_memory, a.with_history)
    hook = TrajectoryCallback(store, ignore_tools={t.name for t in recall_tools} | DEEPAGENT_INTERNAL_TOOLS)
    callbacks = [hook] if use_memory else []  # control runs leave the memory db untouched

    print(f"[memory] {'ON' if use_memory else 'OFF (control run)'} - db {a.db}")
    print(f"[session] {state['session']}   (commands: /steps /sessions /new /quit)\n")

    while True:
        try:
            q = (await asyncio.to_thread(input, "you> ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not q:
            continue
        if q == "/quit":
            break
        if handle_command(q, store, state):
            continue

        content = wrap_with_context(store, state["session"], q) if use_memory else q
        turn_start = now_ms()
        tools_used: list[str] = []
        try:
            result = await agent.ainvoke(
                {"messages": [{"role": "user", "content": content}]},
                config={"configurable": {"thread_id": state["session"]},
                        "metadata": {"thread_id": state["session"]},
                        "callbacks": callbacks, "recursion_limit": 60},
            )
            msgs = result["messages"]
            answer = msgs[-1].content
            if a.with_history:  # only this turn's tool calls
                last_user = max(i for i, m in enumerate(msgs) if getattr(m, "type", "") == "human")
                msgs = msgs[last_user:]
            tools_used = [tc["name"] for m in msgs for tc in (getattr(m, "tool_calls", None) or [])]
        except Exception as e:
            answer = f"<agent error: {type(e).__name__}: {e}>"

        if tools_used:
            print(f"  [tools] {', '.join(tools_used)}")
        print(f"agent> {answer}\n")
        if not use_memory:
            continue
        store.record_step(state["session"], TURN, {"question": q}, result=str(answer),
                          tokens=len(str(answer)) // 4, ts=turn_start)

    store.close()


if __name__ == "__main__":
    asyncio.run(main_loop())
