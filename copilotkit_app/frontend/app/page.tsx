"use client";

import { CopilotChat } from "@copilotkit/react-ui";
import { useCopilotChat } from "@copilotkit/react-core";
import { TextMessage, Role } from "@copilotkit/runtime-client-gql";
import { Sidebar } from "@/components/Sidebar";
import { AssistantMessage } from "@/components/AssistantMessage";
import { QUICK_ACTIONS } from "@/lib/types";

function Welcome() {
  const { visibleMessages, appendMessage, isLoading } = useCopilotChat();
  if (visibleMessages && visibleMessages.length > 0) return null;

  const sendQuery = (query: string) => {
    if (isLoading) return;
    void appendMessage(new TextMessage({ content: query, role: Role.User }));
  };

  return (
    <div className="welcome">
      <h2>Mutual Fund Analysis Assistant</h2>
      <p>
        Ask anything about mutual funds — structured flows for complex tasks,
        open-ended analysis for everything else. Pick a quick action below to
        get started.
      </p>
      <div className="chat-quick-actions">
        {QUICK_ACTIONS.map((qa) => (
          <button
            key={qa.label}
            className="btn"
            disabled={isLoading}
            onClick={() => sendQuery(qa.query)}
            title={qa.query}
          >
            {qa.label}
          </button>
        ))}
      </div>
    </div>
  );
}

export default function Page() {
  return (
    <div className="app-shell">
      <Sidebar />
      <main className="main">
        <Welcome />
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
