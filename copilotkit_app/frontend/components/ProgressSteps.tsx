"use client";

import { type PlanItem, type ProgressStep, formatMs, stepDetail, stepLabel } from "@/lib/progress";

function Plan({ plan }: { plan: PlanItem[] }) {
  if (!plan.length) return null;
  const done = plan.filter((p) => p.status === "completed").length;
  return (
    <div className="plan">
      <div className="plan-head">
        Plan <span>{done}/{plan.length}</span>
      </div>
      <ol className="plan-list">
        {plan.map((p, i) => (
          <li key={i} className={`plan-item plan-${p.status}`}>
            <span className="plan-box" aria-hidden="true">
              {p.status === "completed" ? "✓" : ""}
            </span>
            {p.content}
          </li>
        ))}
      </ol>
    </div>
  );
}

function StepRow({ step }: { step: ProgressStep }) {
  const detail = stepDetail(step);
  return (
    <li className={`pstep pstep-${step.status}`}>
      <span className="pstep-mark" aria-hidden="true" />
      <span className="pstep-text">
        <span className="pstep-label">{stepLabel(step.tool)}</span>
        {detail && <span className="pstep-detail">{detail}</span>}
      </span>
      {step.status !== "running" && step.ms != null && (
        <span className="pstep-ms">{formatMs(step.ms)}</span>
      )}
    </li>
  );
}

/** While the agent works: each tool call appears as it starts and ticks off. */
export function LiveProgress({
  steps,
  plan = [],
  mode,
}: {
  steps: ProgressStep[];
  plan?: PlanItem[];
  mode?: string;
}) {
  return (
    <div className="progress-live" aria-live="polite">
      <div className="progress-live-head">
        <span className="progress-spinner" aria-hidden="true" />
        {mode === "deep" ? <span className="deep-badge">Deep research</span> : null}
        {steps.length || plan.length ? "Working…" : "Thinking…"}
      </div>
      <Plan plan={plan} />
      {steps.length > 0 && (
        <ol className="pstep-list">
          {steps.map((s) => (
            <StepRow key={s.id} step={s} />
          ))}
        </ol>
      )}
    </div>
  );
}

/** After the answer: a one-line summary that expands into the steps. */
export function ProgressSummary({
  steps,
  elapsedMs,
  plan = [],
  mode,
}: {
  steps: ProgressStep[];
  elapsedMs?: number | null;
  plan?: PlanItem[];
  mode?: string;
}) {
  if (!steps.length && !plan.length) return null;
  const failed = steps.filter((s) => s.status === "error").length;
  return (
    <details className="progress-summary">
      <summary>
        {mode === "deep" && <span className="deep-badge">Deep research</span>}
        Used {steps.length} {steps.length === 1 ? "tool" : "tools"}
        {elapsedMs ? ` · ${formatMs(elapsedMs)}` : ""}
        {failed ? ` · ${failed} failed` : ""}
      </summary>
      <Plan plan={plan} />
      <ol className="pstep-list">
        {steps.map((s) => (
          <StepRow key={s.id} step={s} />
        ))}
      </ol>
    </details>
  );
}
