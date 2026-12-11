"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { CopilotKit, useCoAgent, useCopilotChatInternal } from "@copilotkit/react-core";
import type { PlanItem, Progress, ProgressStep } from "@/lib/progress";
import { VisualizationTool } from "@/components/VisualizationTool";
import {
  type ChatSummary,
  deleteChat as apiDeleteChat,
  listChats,
  loadChatMessages,
  saveCurrentChat,
} from "@/lib/chats";

// The only agent registered in app/api/copilotkit/route.ts.
export const AGENT_NAME = "deep_agent";

// ----------------------------------------------------------------------------
// UI context: chats (current thread, list, new/open/delete) + sidebar
// ----------------------------------------------------------------------------
interface AppUI {
  threadId: string;
  /** True while a reopened chat's transcript is being fetched. */
  loadingChat: boolean;
  /** A chat started with New chat: show the empty chat window, not the landing. */
  blankChat: boolean;
  /** Deep research toggle: forwarded to the backend with every run. */
  deepResearch: boolean;
  setDeepResearch: (v: boolean) => void;
  chats: ChatSummary[];
  newChat: () => void;
  openChat: (threadId: string) => void;
  deleteChat: (threadId: string) => Promise<void>;
  refreshChats: () => void;
  sidebarCollapsed: boolean;
  setSidebarCollapsed: (v: boolean) => void;
}

const AppUIContext = createContext<AppUI | null>(null);

export function useAppUI(): AppUI {
  const ctx = useContext(AppUIContext);
  if (!ctx) throw new Error("useAppUI must be used within <Providers>");
  return ctx;
}

// ----------------------------------------------------------------------------
// Agent progress: the live run's tool steps, and finished steps per answer
// ----------------------------------------------------------------------------
interface ProgressStore {
  live: Progress | null;
  byMessage: Record<
    string,
    { steps: ProgressStep[]; elapsedMs?: number | null; plan?: PlanItem[]; mode?: string }
  >;
}

const ProgressContext = createContext<ProgressStore>({ live: null, byMessage: {} });

export function useProgress(): ProgressStore {
  return useContext(ProgressContext);
}

/**
 * Lives inside <CopilotKit>: the backend streams `{ progress }` as agent state
 * (STATE_SNAPSHOT) while it works. The final snapshot names the answer's
 * message id, which pins the steps to that answer.
 */
function ProgressCapture({
  setLive,
  pin,
}: {
  setLive: (p: Progress | null) => void;
  pin: (messageId: string, steps: ProgressStep[], elapsedMs?: number, plan?: PlanItem[], mode?: string) => void;
}) {
  const { state } = useCoAgent<{ progress?: Progress }>({ name: AGENT_NAME });
  const progress = state?.progress;
  useEffect(() => {
    if (!progress) return;
    setLive(progress);
    if (!progress.running && progress.message_id) {
      pin(progress.message_id, progress.steps ?? [], progress.elapsed_ms, progress.plan, progress.mode);
    }
  }, [progress, setLive, pin]);
  return null;
}

// ----------------------------------------------------------------------------
// The question each answer belongs to (answer message id -> user's question),
// used e.g. to name downloaded tables after what was asked.
// ----------------------------------------------------------------------------
const QuestionsContext = createContext<Record<string, string>>({});

export function useQuestionFor(messageId: string | undefined): string {
  const map = useContext(QuestionsContext);
  return (messageId && map[messageId]) || "";
}

// Thread ids must be UUIDs: the backend's chat list only shows UUID threads
// (that is how it tells app chats from CLI / test sessions).
function genId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    return (c === "x" ? r : (r & 0x3) | 0x8).toString(16);
  });
}

/**
 * Lives inside <CopilotKit>. Whenever the thread changes, replaces the chat
 * window's messages with that thread's stored transcript (empty for a new
 * chat), and refreshes the chat list after every finished turn.
 */
function ChatSync({
  threadId,
  setLoadingChat,
  refreshChats,
  setHistorySteps,
  setQuestions,
}: {
  threadId: string;
  setLoadingChat: (v: boolean) => void;
  refreshChats: () => void;
  setHistorySteps: (steps: Record<string, ProgressStep[]>) => void;
  setQuestions: (q: Record<string, string>) => void;
}) {
  const { setMessages, isLoading, stopGeneration, messages } = useCopilotChatInternal();
  const setMessagesRef = useRef(setMessages);
  setMessagesRef.current = setMessages;
  const stopRef = useRef({ stopGeneration, isLoading });
  stopRef.current = { stopGeneration, isLoading };

  useEffect(() => {
    const ctrl = new AbortController();
    // Switching away mid-answer: stop streaming it into the next chat. (The
    // backend still finishes and records that turn under its own thread.)
    if (stopRef.current.isLoading) stopRef.current.stopGeneration();
    setMessagesRef.current([]);
    setLoadingChat(true);
    loadChatMessages(threadId, ctrl.signal)
      .then(({ messages: msgs, steps }) => {
        if (ctrl.signal.aborted) return;
        setHistorySteps(steps);
        if (msgs.length) setMessagesRef.current(msgs);
      })
      .catch(() => {
        /* backend down or new chat: start empty */
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setLoadingChat(false);
      });
    return () => ctrl.abort();
  }, [threadId, setLoadingChat, setHistorySteps]);

  // Keep the chat list current: once this chat's messages stop changing for
  // a moment (a turn finished, or a reopened chat loaded), re-fetch the list.
  // The backend records a turn before it streams the answer, so by then the
  // chat is listed. (CopilotKit's isLoading / onInProgress don't fire
  // reliably for runs in this version.)
  // Keyed on the last message's length too: the assistant bubble appears
  // (as "Thinking…") before the turn is recorded, then fills in as it streams.
  // Pair each answer with the latest question before it.
  useEffect(() => {
    const map: Record<string, string> = {};
    let q = "";
    for (const m of messages ?? []) {
      const role = (m as { role?: string }).role;
      const text = typeof m.content === "string" ? m.content : "";
      if (role === "user") q = text;
      else if (role === "assistant" && m.id && q) map[m.id] = q;
    }
    setQuestions(map);
  }, [messages, setQuestions]);

  const count = messages?.length ?? 0;
  const last = count ? messages[count - 1] : undefined;
  const lastLen = typeof last?.content === "string" ? last.content.length : 0;
  useEffect(() => {
    if (!count) return;
    const t = setTimeout(refreshChats, 1500);
    return () => clearTimeout(t);
  }, [count, lastLen, threadId, refreshChats]);

  return null;
}

export function Providers({ children }: { children: React.ReactNode }) {
  const [threadId, setThreadId] = useState<string>(() => genId());
  const [loadingChat, setLoadingChat] = useState(false);
  const [blankChat, setBlankChat] = useState(false);
  const [deepResearch, setDeepResearchState] = useState(false);
  useEffect(() => {
    try {
      setDeepResearchState(localStorage.getItem("fund-analyst.deep-research") === "1");
    } catch {
      /* default off */
    }
  }, []);
  const setDeepResearch = useCallback((v: boolean) => {
    setDeepResearchState(v);
    try {
      localStorage.setItem("fund-analyst.deep-research", v ? "1" : "0");
    } catch {
      /* not remembered */
    }
  }, []);
  // Stable object: CopilotKit forwards these as AG-UI forwardedProps.
  const runProperties = useMemo(() => ({ research_mode: deepResearch ? "deep" : "standard" }), [deepResearch]);
  const [chats, setChats] = useState<ChatSummary[]>([]);
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(false);
  const [live, setLive] = useState<Progress | null>(null);
  const [byMessage, setByMessage] = useState<ProgressStore["byMessage"]>({});
  const [questions, setQuestionsState] = useState<Record<string, string>>({});
  const setQuestions = useCallback((next: Record<string, string>) => {
    setQuestionsState((prev) => (JSON.stringify(prev) === JSON.stringify(next) ? prev : next));
  }, []);

  const pin = useCallback(
    (messageId: string, steps: ProgressStep[], elapsedMs?: number, plan?: PlanItem[], mode?: string) => {
      setByMessage((prev) =>
        prev[messageId]?.steps.length === steps.length && prev[messageId]?.plan?.length === plan?.length
          ? prev
          : { ...prev, [messageId]: { steps, elapsedMs, plan, mode } }
      );
    },
    []
  );
  const setHistorySteps = useCallback((steps: Record<string, ProgressStep[]>) => {
    setByMessage(Object.fromEntries(Object.entries(steps).map(([id, st]) => [id, { steps: st }])));
  }, []);
  const progressValue = useMemo<ProgressStore>(() => ({ live, byMessage }), [live, byMessage]);

  const refreshChats = useCallback(() => {
    listChats()
      // Same list -> keep the old array, so nothing re-renders.
      .then((next) =>
        setChats((prev) => (JSON.stringify(prev) === JSON.stringify(next) ? prev : next))
      )
      .catch(() => {
        /* keep the last list */
      });
  }, []);

  const switchTo = useCallback((id: string) => {
    setThreadId(id);
    saveCurrentChat(id);
    setLive(null); // a run left behind in the old chat must not show here
  }, []);

  // Every visit starts on a fresh chat, so the site opens on the landing
  // page; earlier chats stay one click away in Past chats (Ctrl/Cmd+K).
  // (Reopening the last chat here sent returning visitors straight into it.)
  useEffect(() => {
    saveCurrentChat(threadId);
    refreshChats();
    // Mount only: `threadId` here is the initial id.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshChats]);

  const newChat = useCallback(() => {
    switchTo(genId());
    setBlankChat(true);
  }, [switchTo]);
  const openChat = useCallback(
    (id: string) => {
      if (id !== threadId) switchTo(id);
    },
    [switchTo, threadId]
  );
  const deleteChat = useCallback(
    async (id: string) => {
      await apiDeleteChat(id);
      setChats((cs) => cs.filter((c) => c.thread_id !== id));
      if (id === threadId) {
        switchTo(genId());
        setBlankChat(true);
      }
    },
    [switchTo, threadId]
  );

  const uiValue = useMemo<AppUI>(
    () => ({
      threadId,
      loadingChat,
      blankChat,
      deepResearch,
      setDeepResearch,
      chats,
      newChat,
      openChat,
      deleteChat,
      refreshChats,
      sidebarCollapsed,
      setSidebarCollapsed,
    }),
    [threadId, loadingChat, blankChat, deepResearch, setDeepResearch, chats, newChat, openChat, deleteChat, refreshChats, sidebarCollapsed]
  );

  return (
    <AppUIContext.Provider value={uiValue}>
      <ProgressContext.Provider value={progressValue}>
      <QuestionsContext.Provider value={questions}>
      <CopilotKit
        runtimeUrl="/api/copilotkit"
        agent={AGENT_NAME}
        properties={runProperties}
        // The dev inspector polls a /threads route we don't serve (404s) and
        // pops a promo bubble over the chat toolbar.
        enableInspector={false}
        threadId={threadId}
      >
        <ChatSync
          threadId={threadId}
          setLoadingChat={setLoadingChat}
          refreshChats={refreshChats}
          setHistorySteps={setHistorySteps}
          setQuestions={setQuestions}
        />
        <ProgressCapture setLive={setLive} pin={pin} />
        <VisualizationTool />
        {children}
      </CopilotKit>
      </QuestionsContext.Provider>
      </ProgressContext.Provider>
    </AppUIContext.Provider>
  );
}
