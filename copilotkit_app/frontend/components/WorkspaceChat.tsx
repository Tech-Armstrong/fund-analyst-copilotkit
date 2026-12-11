"use client";

import { CopilotChat } from "@copilotkit/react-ui";
import { AssistantMessage } from "@/components/AssistantMessage";

/** The full-page chat. Loaded on demand from app/page.tsx (see there). */
export default function WorkspaceChat() {
  return (
    <CopilotChat
      AssistantMessage={AssistantMessage}
      labels={{
        title: "Fund Analyst",
        initial:
          "Hi! I'm your mutual fund analysis assistant. Ask me to screen funds, compare benchmarks, inspect holdings, and more.",
        placeholder: "Ask about mutual funds...",
      }}
    />
  );
}
