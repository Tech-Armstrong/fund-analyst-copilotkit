"use client";

import { useEffect, useState } from "react";
import { CopilotChat } from "@copilotkit/react-ui";
import { useCopilotChatInternal } from "@copilotkit/react-core";
import { TextMessage, Role } from "@copilotkit/runtime-client-gql";
import { Sidebar } from "@/components/Sidebar";
import { AssistantMessage } from "@/components/AssistantMessage";
import { Landing } from "@/components/Landing";
import { CommandMenu } from "@/components/CommandMenu";
import { useAppUI } from "@/components/Providers";
import { DeepResearchToggle } from "@/components/DeepResearchToggle";
import { ResearchInstructions } from "@/components/ResearchInstructions";

export default function Page() {
  // `messages` (not `visibleMessages`, which this CopilotKit version leaves
  // undefined) is what a reopened chat's transcript is loaded into.
  const { messages, appendMessage, isLoading } = useCopilotChatInternal();
  const [leaving, setLeaving] = useState(false);
  // On the landing page the sidebar starts as a slim rail (expandable).
  const [landingRail, setLandingRail] = useState(true);
  const { threadId, loadingChat, blankChat, chats } = useAppUI();

  // New / switched chat: back to the landing until it has messages.
  useEffect(() => setLeaving(false), [threadId]);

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
  const started = (messages?.length ?? 0) > 0 || leaving || reopening || blankChat;

  const startWith = (query: string) => {
    if (isLoading) return;
    setLeaving(true);
    void appendMessage(new TextMessage({ content: query, role: Role.User }));
  };

  if (!started) {
    return (
      <div className="app-shell landing-shell">
        <CommandMenu />
        <Sidebar collapsed={landingRail} onCollapsedChange={setLandingRail} />
        <div className="landing-host">
          <Landing onSubmit={startWith} disabled={isLoading} />
        </div>
      </div>
    );
  }

  return (
    <div className="app-shell app-shell-enter">
      <CommandMenu />
      <Sidebar />
      <main className="main">
        <div className="chat-toolbar">
          <DeepResearchToggle />
          <ResearchInstructions />
        </div>
        <div className="chat-wrap">
          <CopilotChat
            AssistantMessage={AssistantMessage}
            labels={{
              title: "Fund Analyst",
              initial:
                "Hi! I'm your mutual fund analysis assistant. Ask me to screen funds, compare benchmarks, inspect holdings, and more.",
              placeholder: "Ask about mutual funds...",
            }}
          />
        </div>
      </main>
    </div>
  );
}
