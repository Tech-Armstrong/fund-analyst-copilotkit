# Agent trajectory memory (relate, an embedded graph database)

An experiment, kept separate from the main app. It gives the fund-analyst agent a
graph memory of its own tool calls, so the agent can look back at what it did,
within a session and across sessions.

It is built on [relate](https://relatedb.ai/) (`pip install relate-db`), an
embedded Cypher graph database. It runs inside the Python process with no server,
and it stores data in memory or in a single `.rl` file. The schema follows the
[agent trajectory timeline](https://relatedb.ai/cookbook/agent-trajectory-timeline/)
cookbook recipe.

## Run it

```bash
pip install -r requirements.txt
python demo.py          # in-memory
python demo.py --file   # writes ./trajectory.rl, then reopens it
```

The demo is offline. Stub tools use realistic fund-analysis tool names and arguments and are called through LangChain, so the callback hook is exercised for real.

## Live recall test with the real agent

Use the project venv (it has deepagents and langchain-mcp-adapters, and relate-db is installed there):

```powershell
cd agent_trajectory_memory
..\.venv\Scripts\python mcp_chat.py --session day1   # Test_backend deep agent + mf-mcp tools
```

- `mcp_chat.py` builds the agent with `Test_backend/main.py`'s own `build_agent()`, so it
  uses the same model, MCP OAuth token cache and system prompt. It adds 7 `recall_*`
  tools and **turns chat history off**, so anything the agent recalls must come from the graph.
- `--with-history` keeps the MemorySaver, as production does. `--no-memory` is the control run:
  no graph, no history, and nothing is written to the memory database.
- Commands: `/steps` (this session's timeline), `/sessions`, `/new` (new session in the
  same process), `/quit`. Memory is saved in `mcp_memory.rl`; delete the file to reset.

## Graph

```
(:Session {id})-[:STEP {ts, seq, tokens}]->(:Step {tool, args_json, fp, ok, error, result_preview})
                                              ├─[:CALLED]──>(:Tool {name})
                                              ├─[:ABOUT]───>(:Entity {kind, name})   e.g. Fund, Benchmark
                                              ├─[:RETRY_OF]>(:Step)                  same call, failed earlier
                                              └─[:SPAWNED]─>(:Step)                  task -> its sub-agent's steps
```

- `ts` is epoch milliseconds stored as an **integer** on the relationship. relate
  keeps relationships sorted by an integer `ts`, so "latest N" stops after N hops.
  A datetime `ts` silently breaks that ordering, and a schema constraint rejects it.
- `tokens` sits on the relationship, so budget queries never touch `Step` nodes.
- `ABOUT` and `RETRY_OF` are additions beyond the cookbook. They turn a log into a
  graph you can query by entity and by retry chain.
- deepagents' `task` (hand-off to a sub-agent) is recorded at its **start** time, so
  it sorts before the work it delegated, with a `SPAWNED` edge to each step the
  sub-agent made (found from LangChain's run tree). `recall_step_result` returns
  `spawned` / `spawned_by`; `GET /memory/threads/{id}/steps` shows `spawned`.

## Scenarios the demo shows

| # | Agent question | Method |
|---|---|---|
| 1 | "What have I done so far this conversation?" (text injected into each turn) | `context_block` |
| 2 | "Am I re-running the same call?" (redundant or stuck, not a retry that recovered) | `detect_loop` |
| 3 | "What failed, and did a retry recover?" | `failures` |
| 4 | "Did any session already fetch this exact data recently?" | `find_prior_result` |
| 5 | "What do we already know about HDFC Flexi Cap Fund?" (all sessions) | `entity_history` |
| 6 | "Which funds get analysed together with this one?" | `related_entities` |
| 7 | Steps and tokens per session | `budget` |
| 8 | Replay after the UI disconnects or the server restarts | `steps_since` |
| 9 | Steps written late with an older timestamp still sort correctly | `record_step(ts=...)` |

## Wired into the server

`Test_backend/trajectory_memory.py` connects this folder to the live deep agent
(`Test_backend/server.py`, port 8001): one `TrajectoryStore` on
`Test_backend/agent_memory.rl`, the `TrajectoryCallback` on every `ainvoke`, the
`recall_*` tools plus `MEMORY_RULES` in the agent, and a context block prepended
to a thread's first turn after a restart. `TRAJECTORY_MEMORY=0` disables it.
Inspect it at `GET /memory/status`, `/memory/threads`, `/memory/threads/{id}/steps`.

## Constraints

- **One connection per file per process.** relate locks the `.rl` file, and a
  connection belongs to the thread that opened it. `TrajectoryStore` owns that
  connection on a single worker thread, so it is safe to call from any thread.
  But two server processes (for example uvicorn `--workers 2`) cannot share one file.
- The callback's `tokens` value is an estimate (output characters / 4) of how much
  the result adds to the context window. It is not a count of LLM tokens.
- Tool results are stored up to 4,000 characters. The per-turn summary shows 600 characters
  per step, marks anything longer as TRUNCATED, and points the agent at `recall_step_result`.
  When it showed only 120 characters, the agent invented a missing return figure, so keep that marker.
- Entities are tagged from tool arguments and also from JSON results (scheme_code / scheme_name),
  but only when a result describes at most 5 records. That way a call made with only a scheme code
  is still found by fund name.
