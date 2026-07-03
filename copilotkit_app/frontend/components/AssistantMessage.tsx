"use client";

import type { ReactNode } from "react";
import type { AssistantMessageProps } from "@copilotkit/react-ui";
import { Markdown } from "@copilotkit/react-ui";
import { useAppUI, useTraceStore } from "@/components/Providers";
import { TracePanel } from "@/components/TracePanel";

/**
 * Custom assistant bubble used by <CopilotChat>. Renders the markdown response
 * (tables, code, etc. like Streamlit's st.markdown) and, below it, the Trace
 * panel for that turn (commands / action / dialogue stack / memory).
 */
export function AssistantMessage(props: AssistantMessageProps) {
  const { message, isCurrentMessage, isLoading, isGenerating } = props;
  const content = message?.content ?? "";
  const messageId = (message as { id?: string } | undefined)?.id;

  // Generative UI for this turn (e.g. the `render_visualization` chart tool).
  // With a custom AssistantMessage, CopilotKit no longer renders tool-call
  // components automatically — we must surface them via `message.generativeUI()`.
  const generativeUI =
    (message as { generativeUI?: () => ReactNode } | undefined)?.generativeUI?.() ??
    props.subComponent ??
    null;

  const { showTrace } = useAppUI();
  const { snapshots, latest } = useTraceStore();

  // Prefer the snapshot captured for this exact message; fall back to the most
  // recent snapshot for the message currently being rendered.
  const snapshot =
    (messageId && snapshots[messageId]) ||
    (isCurrentMessage ? latest : null) ||
    null;

  const stillStreaming = isLoading || isGenerating;

  if (!content && !generativeUI && stillStreaming) {
    return (
      <div className="copilotKitAssistantMessage">
        <span className="muted-caption">Thinking…</span>
      </div>
    );
  }

  return (
    <div className="copilotKitAssistantMessage">
      {content && (
        <div className="md">
          <Markdown content={content} />
        </div>
      )}
      {generativeUI}
      {showTrace && !stillStreaming && snapshot && (
        <TracePanel snapshot={snapshot} />
      )}
    </div>
  );
}
