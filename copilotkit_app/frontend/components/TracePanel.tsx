"use client";

import type { TraceSnapshot } from "@/lib/types";

function titleCase(s: string): string {
  return s
    .replace(/_/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

/**
 * React port of `render_debug_panel` in app.py: command pills, action badge,
 * dialogue-stack frames (with slots/missing), and a memory indicator.
 */
export function TracePanel({ snapshot }: { snapshot: TraceSnapshot | null }) {
  if (!snapshot) return null;

  const { commands = [], action = "unknown", active_frames = [], memory = {} } =
    snapshot;

  // Top of stack first (mirrors `reversed(active_frames)` in app.py).
  const frames = [...active_frames].reverse();

  return (
    <details className="trace">
      <summary>Trace</summary>
      <div className="trace-body">
        {commands.length > 0 && (
          <div className="row">
            <strong>Commands:</strong>{" "}
            {commands.map((cmd, i) => {
              const type = String(cmd[0]);
              return (
                <span key={i} className={`cmd-pill cmd-${type}`}>
                  {type}
                </span>
              );
            })}
            {commands.map((cmd, i) => {
              const type = String(cmd[0]);
              const params = (cmd[1] ?? {}) as Record<string, unknown>;
              const visible = Object.fromEntries(
                Object.entries(params).filter(([k]) => !k.startsWith("_"))
              );
              if (Object.keys(visible).length === 0) return null;
              return (
                <div className="debug-box" key={`p-${i}`}>
                  {type}: {JSON.stringify(visible)}
                </div>
              );
            })}
          </div>
        )}

        <div className="row">
          <strong>Action:</strong>{" "}
          <span className={`badge badge-${action}`}>{action}</span>
        </div>

        {frames.length > 0 && (
          <div className="row">
            <strong>Dialogue Stack:</strong>
            {frames.map((frame, i) => {
              const isTop = i === 0;
              const frameClass = isTop
                ? "stack-frame-active"
                : frame.status === "interrupted"
                  ? "stack-frame-interrupted"
                  : "";
              const pointer = isTop ? "→" : "  ";
              const visibleSlots = Object.entries(frame.slots ?? {}).filter(
                ([k]) => !k.startsWith("_")
              );
              return (
                <div className={`stack-frame ${frameClass}`} key={i}>
                  <div className="frame-head">
                    <span>{pointer}</span>
                    <strong>{titleCase(frame.task)}</strong>
                    <span className={`badge badge-${frame.status}`}>
                      {frame.status}
                    </span>
                  </div>
                  <table className="slot-table">
                    <tbody>
                      {visibleSlots.map(([k, v]) => (
                        <tr key={k}>
                          <td className="slot-key">{k}</td>
                          <td className="slot-val">{String(v)}</td>
                        </tr>
                      ))}
                      {(frame.missing ?? []).map((m) => (
                        <tr key={`m-${m}`}>
                          <td className="slot-key">{m}</td>
                          <td className="slot-missing">waiting</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              );
            })}
          </div>
        )}

        {memory?.has_memory && (
          <div className="row muted-caption">
            <strong>Memory:</strong>{" "}
            {memory.has_summary ? "summarized" : "buffering"} (
            {memory.total_messages ?? 0} msgs)
          </div>
        )}
      </div>
    </details>
  );
}
