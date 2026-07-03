"use client";

import { useCopilotChat } from "@copilotkit/react-core";
import { useAppUI, useTraceStore } from "@/components/Providers";

function titleCase(s: string): string {
  return s.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

export function Sidebar() {
  const { showTrace, setShowTrace, newThread } = useAppUI();
  const { state } = useTraceStore();
  const { reset } = useCopilotChat();

  const frames = [...(state?.active_frames ?? [])].reverse();
  const memory = state?.memory ?? {};
  const completed = state?.completed_count ?? 0;

  const clearConversation = () => {
    reset();
    newThread();
  };

  return (
    <aside className="sidebar">
      <div>
        <h2 className="brand-title">Fund Analyst</h2>
        <p className="brand-sub">CopilotKit + AG-UI &middot; v1.0</p>
      </div>

      <div className="divider" />

      <label className="toggle-row">
        <span>Show trace panel</span>
        <span className="switch">
          <input
            type="checkbox"
            checked={showTrace}
            onChange={(e) => setShowTrace(e.target.checked)}
          />
          <span className="track" />
        </span>
      </label>

      <div className="divider" />

      <p className="section-label">Dialogue Stack</p>
      {frames.length > 0 ? (
        frames.map((frame, i) => {
          const isTop = i === 0;
          const icon = isTop ? "●" : frame.status === "interrupted" ? "◐" : "○";
          const visibleSlots = Object.entries(frame.slots ?? {}).filter(
            ([k]) => !k.startsWith("_")
          );
          return (
            <div key={i} style={{ marginBottom: 10 }}>
              <div style={{ fontSize: 13 }}>
                <span style={{ marginRight: 6 }}>{icon}</span>
                <strong>{titleCase(frame.task)}</strong>{" "}
                <span className={`badge badge-${frame.status}`}>
                  {frame.status}
                </span>
              </div>
              {visibleSlots.length > 0 && (
                <div className="debug-box">
                  {visibleSlots.map(([k, v]) => (
                    <div key={k}>
                      {k}: {String(v)}
                    </div>
                  ))}
                </div>
              )}
            </div>
          );
        })
      ) : (
        <p className="muted-caption">Stack is empty — no active tasks</p>
      )}
      {completed > 0 && (
        <p className="muted-caption" style={{ marginTop: 8 }}>
          Completed: {completed}
        </p>
      )}

      <div className="divider" />

      <p className="section-label">Memory</p>
      {memory?.has_memory ? (
        memory.has_summary ? (
          <p className="muted-caption">
            Summarized — {memory.total_messages ?? 0} messages in buffer
          </p>
        ) : (memory.total_messages ?? 0) > 0 ? (
          <p className="muted-caption">
            {memory.total_messages} messages (no summary yet)
          </p>
        ) : (
          <p className="muted-caption">Empty — no messages yet</p>
        )
      ) : (
        <p className="muted-caption">Not initialized</p>
      )}

      <div className="divider" />

      <button className="btn btn-danger" onClick={clearConversation}>
        Clear Conversation
      </button>

      <div className="divider" />

      <div className="help-text">
        <strong>Structured flows:</strong> screening, benchmarks, holdings, AUM,
        overlaps
        <br />
        <strong>Open lane:</strong> any MF question passes through to agents
        <br />
        <strong>Repairs:</strong> corrections, follow-ups, interruptions
      </div>
    </aside>
  );
}
