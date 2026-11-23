import {
  CopilotRuntime,
  ExperimentalEmptyAdapter,
  copilotRuntimeNextJSAppRouterEndpoint,
} from "@copilotkit/runtime";
import { InMemoryAgentRunner } from "@copilotkit/runtime/v2";
import { type BaseEvent, EventType, HttpAgent, type Message } from "@ag-ui/client";
import { Observable } from "rxjs";
import { NextRequest } from "next/server";

// One brain: the LangChain deep agent + remote MCP server with trajectory
// memory (Test_backend/server.py, port 8001).
const DEEP_AGENT_URL =
  process.env.DEEP_AGENT_URL ?? "http://127.0.0.1:8001/";
const BACKEND_BASE = DEEP_AGENT_URL.replace(/\/+$/, "");

/**
 * When the chat view opens a thread, CopilotKit "connects" and replays that
 * thread's history from the runner. The default in-memory runner only knows
 * threads run by THIS Next.js process, so a chat reopened from the chat list
 * (or after a dev-server restart) would replay as empty and wipe the
 * transcript. This runner falls back to the transcript the backend stored
 * (GET /chats/{id}/messages) and replays it as one MESSAGES_SNAPSHOT.
 */
class StoredHistoryRunner extends InMemoryAgentRunner {
  connect(request: { threadId: string }): Observable<BaseEvent> {
    if (this.getThreadEvents(request.threadId).length > 0) {
      return super.connect(request);
    }
    return new Observable<BaseEvent>((sub) => {
      const ctrl = new AbortController();
      fetch(`${BACKEND_BASE}/chats/${encodeURIComponent(request.threadId)}/messages`, {
        signal: ctrl.signal,
      })
        .then((r) => (r.ok ? r.json() : { messages: [] }))
        .then((body: { messages?: Message[] }) => {
          const messages = body.messages ?? [];
          if (messages.length) {
            const runId = `history-${request.threadId}`;
            sub.next({ type: EventType.RUN_STARTED, threadId: request.threadId, runId } as BaseEvent);
            sub.next({ type: EventType.MESSAGES_SNAPSHOT, messages } as BaseEvent);
            sub.next({ type: EventType.RUN_FINISHED, threadId: request.threadId, runId } as BaseEvent);
          }
          sub.complete();
        })
        .catch(() => sub.complete()); // backend down: open the thread empty
      return () => ctrl.abort();
    });
  }
}

const serviceAdapter = new ExperimentalEmptyAdapter();

const runtime = new CopilotRuntime({
  agents: {
    // Must match the `agent` prop on <CopilotKit> (components/Providers.tsx).
    deep_agent: new HttpAgent({ url: DEEP_AGENT_URL }),
  },
  runner: new StoredHistoryRunner(),
});

export const POST = async (req: NextRequest) => {
  const { handleRequest } = copilotRuntimeNextJSAppRouterEndpoint({
    runtime,
    serviceAdapter,
    endpoint: "/api/copilotkit",
  });

  return handleRequest(req);
};
