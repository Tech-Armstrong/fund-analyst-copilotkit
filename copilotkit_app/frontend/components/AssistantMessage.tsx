"use client";

import { useMemo, type ReactNode } from "react";
import type { AssistantMessageProps } from "@copilotkit/react-ui";
import { Markdown } from "@copilotkit/react-ui";
import { useProgress, useQuestionFor } from "@/components/Providers";
import { LiveProgress, ProgressSummary } from "@/components/ProgressSteps";
import { DataTable } from "@/components/DataTable";
import { questionSlug, splitMarkdownTables } from "@/lib/mdTables";

/**
 * Custom assistant bubble used by <CopilotChat>. Renders the markdown response
 * with its tables as <DataTable>s, followed by any generative UI (charts) for
 * that turn. While the agent works it shows the tool steps live; afterwards
 * they collapse into a "Used N tools" line above the answer.
 */
export function AssistantMessage(props: AssistantMessageProps) {
  const { message, isLoading, isGenerating, isCurrentMessage } = props;
  const content = message?.content ?? "";
  const messageId = (message as { id?: string } | undefined)?.id;
  const { live, byMessage } = useProgress();
  const pinned = messageId ? byMessage[messageId] : undefined;
  const segments = useMemo(() => splitMarkdownTables(content), [content]);
  const question = useQuestionFor(messageId);
  const slug = questionSlug(question);

  // Generative UI for this turn (e.g. the `render_visualization` chart tool).
  // With a custom AssistantMessage, CopilotKit no longer renders tool-call
  // components automatically — we must surface them via `message.generativeUI()`.
  const generativeUI =
    (message as { generativeUI?: () => ReactNode } | undefined)?.generativeUI?.() ??
    props.subComponent ??
    null;

  const stillStreaming = isLoading || isGenerating;

  // The agent is still working on this (latest, still empty) answer. Keyed on
  // our own progress state: CopilotKit's isLoading / isGenerating are not set
  // on this placeholder in this version.
  const working = !content && (stillStreaming || (isCurrentMessage && !!live?.running));

  if (working) {
    return (
      <div className="copilotKitAssistantMessage">
        <LiveProgress
          steps={live?.running ? live.steps : []}
          plan={live?.running ? live.plan ?? [] : []}
          mode={live?.running ? live.mode : undefined}
        />
      </div>
    );
  }

  return (
    <div className="copilotKitAssistantMessage">
      {pinned && (
        <ProgressSummary
          steps={pinned.steps}
          elapsedMs={pinned.elapsedMs}
          plan={pinned.plan ?? []}
          mode={pinned.mode}
        />
      )}
      {content && (
        <div className="md">
          {segments.map((seg, i) =>
            seg.kind === "table" ? (
              <DataTable
                key={i}
                header={seg.header}
                rows={seg.rows}
                fileName={
                  slug
                    ? slug + (segments.slice(0, i).some((x) => x.kind === "table") ? `-${segments.slice(0, i + 1).filter((x) => x.kind === "table").length}` : "")
                    : undefined
                }
              />
            ) : seg.text.trim() ? (
              <Markdown key={i} content={seg.text} />
            ) : null
          )}
        </div>
      )}
      {generativeUI}
    </div>
  );
}
