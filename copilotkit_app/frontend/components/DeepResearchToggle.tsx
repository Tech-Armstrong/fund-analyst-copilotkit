"use client";

import { useAppUI } from "@/components/Providers";

/**
 * Deep research: the next questions go to the fund-researcher subagent, which
 * plans, gathers evidence from several angles and returns a structured report.
 * Off: the agent still hands research-type questions to it on its own.
 */
export function DeepResearchToggle({ compact = false }: { compact?: boolean }) {
  const { deepResearch, setDeepResearch } = useAppUI();
  return (
    <label
      className={`deep-toggle ${deepResearch ? "is-on" : ""} ${compact ? "is-compact" : ""}`}
      title={
        deepResearch
          ? "Deep research is on: planned, multi-angle research with a structured report (slower)"
          : "Turn on for planned, multi-angle research with a structured report"
      }
    >
      <input
        type="checkbox"
        checked={deepResearch}
        onChange={(e) => setDeepResearch(e.target.checked)}
      />
      <span className="deep-toggle-track" aria-hidden="true" />
      Deep research
    </label>
  );
}
