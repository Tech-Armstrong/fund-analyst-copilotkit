"""
FastAPI AG-UI backend for the CopilotKit experiment.

Exposes a single AG-UI compatible endpoint (POST /) that the Next.js
CopilotKit runtime connects to via `@ag-ui/client`'s HttpAgent. Each request
is bridged to the SAME `ConversationControlLayer` brain used by the Streamlit
app, keyed by `thread_id` so dialogue stack + memory persist across turns.

Run:
    cd copilotkit_app/backend
    uvicorn server:app --reload --port 8000
"""

from __future__ import annotations

import json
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
import viz

app = FastAPI(title="Fund Analyst AG-UI Backend")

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
    """Warm up the shared agent brain so the first request isn't slow."""
    err = await anyio.to_thread.run_sync(agent_session.warmup)
    if err:
        print("=" * 70)
        print("WARNING: agent backend failed to warm up at startup:")
        print(err)
        print("=" * 70)
    else:
        print("Fund Analyst agent backend ready.")


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


def _latest_user_message(input_data: RunAgentInput) -> str:
    """Pull the most recent user message text out of the AG-UI run input."""
    for msg in reversed(input_data.messages or []):
        role = getattr(msg, "role", None)
        if role == "user":
            content = getattr(msg, "content", None)
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                # Some clients send content parts; join any text parts.
                parts = []
                for part in content:
                    text = getattr(part, "text", None) or (
                        part.get("text") if isinstance(part, dict) else None
                    )
                    if text:
                        parts.append(text)
                return "".join(parts)
    return ""


def _iter_chunks(text: str, size: int = _CHUNK_SIZE):
    for i in range(0, len(text), size):
        yield text[i : i + size]


@app.post("/")
async def agent_endpoint(input_data: RunAgentInput, request: Request):
    encoder = EventEncoder(accept=request.headers.get("accept"))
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

        try:
            user_text = _latest_user_message(input_data)

            ccl = agent_session.get_ccl(thread_id)

            if user_text.strip():
                # The CCL is synchronous and may call out to LLMs/DBs;
                # run it off the event loop.
                response_text = await anyio.to_thread.run_sync(
                    ccl.handle_message, user_text
                )
            else:
                response_text = "How can I help you with mutual fund analysis?"

            debug = ccl.get_debug_info()

            # Pull an explicit ```chart``` block out of the answer (preferred,
            # deterministic) and remove it from the text shown to the user.
            viz_spec, response_text = viz.split_chart_block(response_text or "")
            if viz_spec:
                print(
                    f"📊 chart block found: {len(viz_spec['categories'])} categories, "
                    f"{len(viz_spec['series'])} series"
                )

            # --- Assistant text message ---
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

            # --- Generative UI: chart any time-series / tabular data ---
            # If the agent didn't emit an explicit chart block, fall back to
            # parsing a markdown table, then to an LLM that structures prose.
            # When a spec is found, emit a `render_visualization` tool call so
            # the frontend draws a bar graph + pie chart (useRenderToolCall).
            if viz_spec is None:
                try:
                    viz_spec = await anyio.to_thread.run_sync(
                        viz.build_viz_spec, response_text or "", agent_session.get_llm()
                    )
                except Exception:  # noqa: BLE001 - charting must never break the chat
                    viz_spec = None
                if viz_spec:
                    print("📊 chart spec from fallback (table/LLM)")

            if not viz_spec:
                print("📊 no chartable data in this answer")

            if viz_spec:
                print("📊 emitting render_visualization tool call")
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

            # --- Shared agent state (powers sidebar + trace panels) ---
            yield encoder.encode(
                StateSnapshotEvent(
                    type=EventType.STATE_SNAPSHOT,
                    snapshot={
                        "last_turn": {
                            "commands": debug.get("commands", []),
                            "action": debug.get("action", "unknown"),
                            "message_id": message_id,
                        },
                        "active_frames": debug.get("active_frames", []),
                        "completed_count": debug.get("completed_count", 0),
                        "memory": debug.get("memory", {}),
                        "stack_summary": debug.get("stack_summary", ""),
                    },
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
            yield encoder.encode(
                RunErrorEvent(
                    type=EventType.RUN_ERROR,
                    message=str(exc),
                )
            )

    return StreamingResponse(
        event_generator(),
        media_type=encoder.get_content_type(),
    )
