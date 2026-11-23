# Fund Analyst — CopilotKit frontend

A Next.js + CopilotKit UI for one agent: the LangChain **deep agent** with the
remote mf-mcp tools and trajectory memory, served by `Test_backend/server.py`
over the [AG-UI](https://docs.ag-ui.com) protocol.

```
Browser (3000) ──▶ /api/copilotkit (CopilotRuntime) ──▶ HttpAgent "deep_agent"
                                                          │
                                   Test_backend/server.py (8001), POST /
                                     deep agent + mf-mcp + trajectory memory
```

## Running (two terminals, from the project root)

### 1. Backend — port 8001

```powershell
cd Test_backend
..\.venv\Scripts\python -m pip install -r requirements.txt   # first time only
..\.venv\Scripts\python -m uvicorn server:app --port 8001 --loop asyncio:SelectorEventLoop
```

Run a single worker (the default): trajectory memory holds the only
connection to `agent_memory.rl`. Keep `--loop asyncio:SelectorEventLoop` on
Windows: with the default proactor loop, one client dropping a connection at
the wrong moment (`WinError 64`) closes the listening socket and the server
stops answering while its process stays up. Use the sidebar's **Connect** button the first
time to complete the MCP OAuth step.

### 2. Frontend — port 3000

```powershell
cd copilotkit_app\frontend
npm install        # first time only
npm run dev
```

Open http://localhost:3000. Override the backend URL with `DEEP_AGENT_URL`.

## How it works

- Each chat has a `thread_id` (a new one per page load or **Clear
  Conversation**). The backend keys the deep agent's MemorySaver history and
  the trajectory-memory session on it.
- Answers stream back as AG-UI text events. A ```` ```chart ```` block in the
  answer, or a markdown table, becomes a `render_visualization` tool call that
  the frontend draws.
- Cross-chat recall ("what did we compare last time?") and recovery after a
  server restart come from trajectory memory — see
  `agent_trajectory_memory/README.md`.
- `/screener` is a separate Fund Screener page backed by the `/screener/*`
  endpoints of the same server.
