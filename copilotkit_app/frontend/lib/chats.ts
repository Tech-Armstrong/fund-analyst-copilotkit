// Chat list API (Test_backend/server.py /chats, built from trajectory memory).
import type { ProgressStep } from "@/lib/progress";

export const BACKEND_URL =
  process.env.NEXT_PUBLIC_DEEP_AGENT_URL ?? "http://127.0.0.1:8001";

export interface ChatSummary {
  thread_id: string;
  title: string;
  turns: number;
  created_ms: number;
  last_active_ms: number;
}

// AG-UI message shape accepted by setMessages().
export interface StoredMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  toolCalls?: {
    id: string;
    type: "function";
    function: { name: string; arguments: string };
  }[];
}

export async function listChats(signal?: AbortSignal): Promise<ChatSummary[]> {
  const res = await fetch(`${BACKEND_URL}/chats?limit=50`, { signal });
  if (!res.ok) throw new Error(`GET /chats ${res.status}`);
  return ((await res.json()).chats ?? []) as ChatSummary[];
}

export interface StoredChat {
  messages: StoredMessage[];
  /** Tool steps per answer message id (the collapsed "Used N tools" line). */
  steps: Record<string, ProgressStep[]>;
}

export async function loadChatMessages(
  threadId: string,
  signal?: AbortSignal
): Promise<StoredChat> {
  const res = await fetch(
    `${BACKEND_URL}/chats/${encodeURIComponent(threadId)}/messages`,
    { signal }
  );
  if (!res.ok) throw new Error(`GET /chats/${threadId}/messages ${res.status}`);
  const body = await res.json();
  return { messages: body.messages ?? [], steps: body.steps ?? {} };
}

export async function deleteChat(threadId: string): Promise<void> {
  const res = await fetch(`${BACKEND_URL}/chats/${encodeURIComponent(threadId)}`, {
    method: "DELETE",
  });
  if (!res.ok) throw new Error(`DELETE /chats/${threadId} ${res.status}`);
}

// The open chat survives a page reload. Storage can be unavailable (private
// mode, blocked site data), so every access is guarded.
const CURRENT_KEY = "fund-analyst.current-chat";

export function loadCurrentChat(): string | null {
  try {
    return window.localStorage.getItem(CURRENT_KEY);
  } catch {
    return null;
  }
}

export function saveCurrentChat(threadId: string): void {
  try {
    window.localStorage.setItem(CURRENT_KEY, threadId);
  } catch {
    /* not persisted; the chat still works */
  }
}

export function relativeTime(ms: number, now = Date.now()): string {
  const s = Math.max(0, Math.round((now - ms) / 1000));
  if (s < 60) return "just now";
  const m = Math.round(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.round(m / 60);
  if (h < 24) return `${h}h ago`;
  const d = Math.round(h / 24);
  if (d < 7) return `${d}d ago`;
  return new Date(ms).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}
