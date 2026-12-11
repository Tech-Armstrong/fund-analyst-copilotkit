"use client";

import { useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { useCopilotChatInternal } from "@copilotkit/react-core";
import { TextMessage, Role } from "@copilotkit/runtime-client-gql";
import { Sidebar } from "@/components/Sidebar";
import { Landing } from "@/components/Landing";
import { CommandMenu } from "@/components/CommandMenu";
import { BubbleStub } from "@/components/BubbleStub";
import { useAppUI } from "@/components/Providers";
import { DeepResearchToggle } from "@/components/DeepResearchToggle";
import { ResearchInstructions } from "@/components/ResearchInstructions";

// The chat UI (markdown, code highlighting, the popup) is the heaviest code
// in the app and the landing page needs none of it to paint or scroll, so it
// loads in its own chunk once the page is up.
const loadBubble = () => import("@/components/ChatBubble").then((m) => m.ChatBubble);
const ChatBubble = dynamic(loadBubble, { ssr: false });
const WorkspaceChat = dynamic(() => import("@/components/WorkspaceChat"), {
  ssr: false,
  loading: () => <div className="chat-loading" aria-busy="true" />,
});

export default function Page() {
  // `messages` (not `visibleMessages`, which this CopilotKit version leaves
  // undefined) is what a reopened chat's transcript is loaded into.
  const { messages, appendMessage, isLoading } = useCopilotChatInternal();
  const [leaving, setLeaving] = useState(false);
  // A chat begun on the landing page lives in the bottom-right bubble until
  // the user expands it into the full workspace.
  const [inBubble, setInBubble] = useState(false);
  const [openSignal, setOpenSignal] = useState(0);
  // "Home" from the workspace: show the landing page again, with the
  // current conversation waiting in the (closed) bubble.
  const [home, setHome] = useState(false);
  const { threadId, loadingChat, blankChat, chats } = useAppUI();
  // The bubble's chat UI loads after the landing's intro has played (or the
  // moment it is wanted); until then a look-alike launcher stands in.
  const [bubbleOn, setBubbleOn] = useState(false); // start loading it
  const [bubbleReady, setBubbleReady] = useState(false); // it is on screen
  const [openOnMount, setOpenOnMount] = useState(false);
  // Its code takes a moment to start up, so wait for a pause in scrolling:
  // a frozen frame mid-scroll is what reads as lag.
  useEffect(() => {
    if (bubbleOn) return;
    let idle = 0;
    let t = 0;
    const start = performance.now();
    const cancelIdle = window.cancelIdleCallback ?? clearTimeout;
    const arm = (ms: number) => {
      clearTimeout(t);
      if (idle) cancelIdle(idle);
      idle = 0;
      t = window.setTimeout(() => {
        const ric = window.requestIdleCallback ?? ((cb: () => void) => window.setTimeout(cb, 1));
        idle = ric(() => setBubbleOn(true), { timeout: 2000 });
      }, ms);
    };
    // Not before the intro has played (3 s), and 1.2 s after the last scroll.
    const busy = () => arm(Math.max(1200, 3000 - (performance.now() - start)));
    const opts = { capture: true, passive: true } as const;
    const events = ["scroll", "wheel", "touchmove", "keydown"] as const;
    events.forEach((e) => window.addEventListener(e, busy, opts));
    arm(3000);
    return () => {
      clearTimeout(t);
      if (idle) cancelIdle(idle);
      events.forEach((e) => window.removeEventListener(e, busy, opts));
    };
  }, [bubbleOn]);
  const wantBubble = () => {
    // Still loading: it opens itself once it mounts.
    if (!bubbleReady) setOpenOnMount(true);
    setBubbleOn(true);
    setOpenSignal((n) => n + 1);
  };

  // New / switched chat: back to the landing until it has messages.
  useEffect(() => {
    setLeaving(false);
    setInBubble(false);
    setHome(false);
  }, [threadId]);

  // New chat: put the cursor in the message box, ready to type.
  useEffect(() => {
    if (!blankChat) return;
    const t = setTimeout(
      () => document.querySelector<HTMLTextAreaElement>(".copilotKitInput textarea")?.focus(),
      150
    );
    return () => clearTimeout(t);
  }, [blankChat, threadId]);

  // While a reopened chat's transcript loads, show the chat shell rather
  // than flashing the landing page.
  const reopening = loadingChat && chats.some((c) => c.thread_id === threadId);
  // The landing page is for arriving at the app; New chat opens an empty
  // chat window instead.
  // Only a question from the user starts a chat: CopilotChat inserts its
  // greeting as an assistant message, and counting that flipped the page
  // between the landing and the workspace in a loop.
  const hasQuestion = (messages ?? []).some((m) => (m as { role?: string }).role === "user");
  const started =
    !home && ((hasQuestion && !inBubble) || leaving || reopening || blankChat);

  const goHome = () => {
    setHome(true);
    setLeaving(false);
    setInBubble(true);
  };
  const expand = () => {
    setHome(false);
    setLeaving(true);
  };

  // Asking from the hero opens the answer in the bubble, keeping the page.
  const startWith = (query: string) => {
    if (isLoading) return;
    setInBubble(true);
    wantBubble();
    void appendMessage(new TextMessage({ content: query, role: Role.User }));
  };

  if (!started) {
    return (
      <>
        {/* No sidebar here: the landing's own nav carries past chats and
            the assistant, so the page stays centred. */}
        <div className="app-shell landing-shell">
          <CommandMenu />
          <div className="landing-host">
            <Landing
              onSubmit={startWith}
              onAsk={wantBubble}
              disabled={isLoading}
            />
          </div>
        </div>
        {bubbleOn && (
          <ChatBubble
            openSignal={openSignal}
            openOnMount={openOnMount}
            onReady={() => setBubbleReady(true)}
            onOpen={() => {
              setInBubble(true);
              setOpenOnMount(false);
            }}
            onExpand={expand}
          />
        )}
        {/* Stays until the real launcher is on screen, so the button never
            blinks out while the chat's code loads. */}
        {!bubbleReady && <BubbleStub onOpen={wantBubble} onWarm={() => void loadBubble()} />}
      </>
    );
  }

  return (
    <div className="app-shell app-shell-enter">
      <CommandMenu />
      <Sidebar />
      <main className="main">
        <div className="chat-toolbar">
          <button type="button" className="home-btn" onClick={goHome} title="Back to the home page (the chat stays in the bubble)">
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M15 18l-6-6 6-6" />
            </svg>
            Home
          </button>
          <DeepResearchToggle />
          <ResearchInstructions />
        </div>
        <div className="chat-wrap">
          <WorkspaceChat />
        </div>
      </main>
    </div>
  );
}
