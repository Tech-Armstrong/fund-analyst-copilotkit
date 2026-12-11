"use client";

import { useLayoutEffect } from "react";
import {
  CopilotPopup,
  useAgentContext,
  useCopilotChatConfiguration,
} from "@copilotkit/react-core/v2";
import { buildContextValue, type ScreenerContext } from "@/lib/screenerContext";
import { RobotIcon } from "@/components/RobotIcon";

/** Same smiling robot as the landing page's assistant bubble. */
function ScreenerRobot() {
  return <RobotIcon className="fa-bubble-bot" />;
}

/** Module-level so the popup's view is not rebuilt (and remounted) on every
    render: CopilotPopup memoises its view on this object's identity. */
const TOGGLE = { openIcon: ScreenerRobot, className: "fa-v2-toggle" };
const LABELS_BASE = {
  modalHeaderTitle: "Fund Analyst",
  welcomeMessageText: "Ask about the funds on screen, or tick a few to compare them.",
  chatDisclaimerText: "For research and education. Not investment advice.",
};

/**
 * Prebuilt CopilotKit popup for the Screener, fed the on-screen (or ticked)
 * funds through `useAgentContext`.
 *
 * That context travels in AG-UI's `context` field, which Test_backend's
 * `_context_block` renders into the prompt — so the agent reasons over the
 * figures already on screen instead of re-fetching them.
 */
export function ScreenerChat({ context }: { context: ScreenerContext }) {
  const selectedCount = context.selected.length;

  // The app-wide <CopilotKit> (Providers.tsx) carries a chat "open" flag
  // that defaults to true, and the popup copies its parent's flag once it
  // has mounted — so arriving from the landing page opened the chat by
  // itself. Close that shared flag before the popup's effects run (layout
  // effects run first), so it starts and stays closed until asked.
  const appChat = useCopilotChatConfiguration();
  const closeAppChat = appChat?.setModalOpen;
  useLayoutEffect(() => {
    closeAppChat?.(false);
    // Once, on arrival: afterwards the launcher owns the popup's state.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const benchCount = context.benchmarks.length;

  useAgentContext({
    description: [
      selectedCount > 0
        ? "Funds the user selected in the Screener"
        : "Funds currently visible in the Screener",
      benchCount > 0 ? "with benchmark indices to compare against" : "",
    ]
      .filter(Boolean)
      .join(" "),
    value: buildContextValue(context),
  });

  return (
    <CopilotPopup
      // Named explicitly: this popup lives under the Screener's v2 provider
      // (see app/screener/layout.tsx), not the app-wide <CopilotKit>.
      agentId="deep_agent"
      // CopilotPopup defaults to defaultOpen=true, so the panel covered the
      // table on every page load. The Screener is a table you read first and
      // ask about second, so it starts closed behind its launcher button.
      defaultOpen={false}
      // Fund comparisons come back as tables — the 420x560 default is tight.
      toggleButton={TOGGLE}
      // Short enough to clear the page header's controls when it opens
      // above the launcher.
      width={540}
      height={640}
      labels={{
        ...LABELS_BASE,
        chatInputPlaceholder:
          selectedCount > 0
            ? "Compare the selected funds…"
            : "Ask about these funds…",
      }}
    />
  );
}
