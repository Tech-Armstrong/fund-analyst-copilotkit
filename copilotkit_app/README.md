# Fund Analyst — CopilotKit experiment

A Next.js + [CopilotKit](https://copilotkit.ai) frontend for the Mutual Fund
Analysis Assistant, running **in parallel** to the existing Streamlit app. Both
UIs talk to the **exact same agent brain** (`ConversationControlLayer` in
`main.py`), just through different surfaces:

| Surface | URL | How it reaches the agent |
| --- | --- | --- |
| Streamlit (existing) | http://localhost:8501 | in-process `ccl.handle_message()` |
| CopilotKit (new) | http://localhost:3000 | Next.js → `/api/copilotkit` → AG-UI backend |
| AG-UI backend (new) | http://localhost:8000 | FastAPI wrapping the same CCL |

```
Browser ──> Next.js (3000) ──> /api/copilotkit (CopilotRuntime + HttpAgent)
                                      │
                                      ▼
                         FastAPI AG-UI server (8000)
                                      │
                                      ▼
              ConversationControlLayer  ◀── shared ──▶  Streamlit (8501)
              (main.py + conversation_control_layer.py + memory.py)
```

Nothing in the original project (`app.py`, `main.py`,
`conversation_control_layer.py`, `memory.py`) was modified.

---

## Folder layout

```
copilotkit_app/
├── backend/
│   ├── agent_session.py     # loads main.py once; one CCL per thread_id
│   ├── server.py            # FastAPI AG-UI endpoint (POST /)
│   └── requirements.txt
└── frontend/
    ├── app/
    │   ├── api/copilotkit/route.ts   # CopilotRuntime -> HttpAgent(:8000)
    │   ├── layout.tsx                # CopilotKit provider + styles
    │   ├── page.tsx                  # sidebar + chat + welcome
    │   └── globals.css               # dark "Fund Analyst" theme
    ├── components/
    │   ├── Providers.tsx     # CopilotKit provider, thread + trace state
    │   ├── Sidebar.tsx       # dialogue stack, memory, quick actions, clear
    │   ├── AssistantMessage.tsx  # markdown response + per-message trace
    │   └── TracePanel.tsx    # command pills / action badge / stack / memory
    └── lib/types.ts          # shared types + the 8 quick actions
```

---

## Prerequisites

- The existing project `.venv` (provides `langchain`, `neo4j`, `dspy`, etc.
  used by `main.py`) and a valid `.env` at the project root.
- Node.js 18+ and npm.

---

## Running (three terminals)

All commands are run from the project root
(`c:\Users\Armstrong Admin\Downloads\Whitelist_agent`).

### 1. Streamlit (unchanged) — optional, port 8501

```powershell
.\.venv\Scripts\streamlit run app.py
```

### 2. AG-UI backend — port 8000

```powershell
.\.venv\Scripts\python -m pip install -r copilotkit_app\backend\requirements.txt   # first time only
.\.venv\Scripts\python -m uvicorn server:app --port 8000 --app-dir copilotkit_app\backend
```

On startup it eagerly imports `main.py` (DB/LLM connections), so the first
request is fast. Watch the log for `Fund Analyst agent backend ready.`

### 3. CopilotKit frontend — port 3000

```powershell
cd copilotkit_app\frontend
npm install        # first time only
npm run dev
```

Open http://localhost:3000.

> If the frontend can't reach the agent, confirm the backend is on port 8000.
> The agent URL can be overridden with the `FUND_ANALYST_AGENT_URL` env var
> when starting Next.js.

---

## How the integration works

- **Backend** (`server.py`): implements the [AG-UI](https://docs.ag-ui.com)
  protocol. Each request carries a `thread_id`; `agent_session.get_ccl()`
  returns (and caches) one `ConversationControlLayer` per thread, so the
  dialogue stack and hybrid memory persist across turns — just like Streamlit's
  `st.session_state`. The blocking `ccl.handle_message()` runs in a worker
  thread, then the response is streamed back as AG-UI text events. A
  `STATE_SNAPSHOT` event carries `ccl.get_debug_info()` (commands, action,
  dialogue stack, memory) to drive the UI panels.
- **Frontend**: `useCoAgent("fund_analyst")` receives the snapshot and renders
  the live Dialogue Stack + Memory viewer in the sidebar, plus a per-message
  Trace panel (a React port of the Streamlit `render_debug_panel`). Quick-action
  buttons inject the same 8 preset queries as the Streamlit app.

## Known limitations (it's an experiment)

- No token-level streaming: `handle_message()` is synchronous, so the full
  reply is sent (chunked) once ready.
- Per-`thread_id` CCL sessions live in memory in a single process (no
  persistence, not multi-worker safe).
- No auth — intended for local experimentation only.
