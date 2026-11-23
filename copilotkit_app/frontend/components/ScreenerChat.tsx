"use client";

import { CopilotPopup, useAgentContext } from "@copilotkit/react-core/v2";
import { buildContextValue, type ScreenerContext } from "@/lib/screenerContext";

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
      width={560}
      height={720}
      labels={{
        modalHeaderTitle: "Analyst",
        chatInputPlaceholder:
          selectedCount > 0
            ? "Compare the selected funds…"
            : "Ask about these funds…",
      }}
    />
  );
}
