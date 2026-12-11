"use client";

import { useRenderTool } from "@copilotkit/react-core/v2";
import { Visualization } from "@/components/LazyVisualization";
import { VizSpecSchema } from "@/lib/viz";

/**
 * v2 renderer for the agent's `render_visualization` tool call.
 *
 * The Screener runs CopilotKit v2, whose provider knows nothing about the
 * v1 `useRenderToolCall` registration in VisualizationTool.tsx — without
 * this, v2 falls back to dumping the tool's raw JSON arguments into the
 * chat. Same `Visualization` component and `VizSpecSchema` as v1, so both
 * surfaces draw identical charts.
 *
 * Render-only: the backend (server.py) decides when to emit the call, so
 * there is no client-side handler to run.
 *
 * Renders nothing itself — mount once inside the v2 provider.
 */
export function VisualizationToolV2() {
  useRenderTool({
    name: "render_visualization",
    parameters: VizSpecSchema,
    // v2 passes the tool arguments as `parameters` (v1 called them `args`).
    render: ({ parameters, status }) => {
      const parsed = VizSpecSchema.safeParse(parameters);
      if (!parsed.success) {
        // Arguments stream in progressively; show a placeholder until the
        // spec is complete rather than flashing a parse error.
        return (
          <div className="viz-card viz-loading">
            <span className="muted-caption">
              {status === "complete"
                ? "Chart data was incomplete."
                : "Preparing visualization…"}
            </span>
          </div>
        );
      }
      return <Visualization spec={parsed.data} />;
    },
  });

  return null;
}
