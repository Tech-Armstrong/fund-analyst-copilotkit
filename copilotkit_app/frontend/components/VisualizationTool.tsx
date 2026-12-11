"use client";

import { useRenderToolCall } from "@copilotkit/react-core";
import { Visualization } from "@/components/LazyVisualization";
import { VizSpecSchema } from "@/lib/viz";

/**
 * Registers a generative-UI tool the agent can invoke to draw charts.
 *
 * This is the CopilotKit 1.59 equivalent of the newer `useComponent` API:
 * `useRenderToolCall` registers a React component as a (render-only) tool keyed
 * by `name`. The agent (server.py) decides when to call it; when it emits a tool
 * call named `render_visualization`, the `render` function below draws the
 * charts inline in the chat.
 *
 * Renders nothing itself — it just registers the tool. Mount it once inside
 * <CopilotKit> (see Providers.tsx).
 */
export function VisualizationTool() {
  useRenderToolCall({
    name: "render_visualization",
    description:
      "Visualize time-series or tabular fund-analysis data as a bar graph and pie chart. " +
      "Use for AUM trends over time, returns/performance over periods, holdings " +
      "composition, and benchmark comparisons. Provide `categories` (x-axis / slice " +
      "labels, e.g. months) and one or more numeric `series`.",
    parameters: [
      { name: "title", type: "string", required: false, description: "Heading shown above the charts." },
      {
        name: "chartType",
        type: "string",
        required: false,
        description: 'One of "line" (series over time), "bar", "pie", or "both".',
      },
      {
        name: "valueLabel",
        type: "string",
        required: false,
        description: 'Unit / axis label, e.g. "₹ Cr" or "%".',
      },
      {
        name: "categories",
        type: "string[]",
        required: true,
        description: "X-axis labels / pie slice labels (e.g. months or stock names).",
      },
      {
        name: "series",
        type: "object[]",
        required: true,
        description: "One or more numeric series to plot.",
        attributes: [
          { name: "name", type: "string", description: "Metric name, e.g. 'AUM (Cr)'." },
          { name: "values", type: "number[]", description: "Values aligned with categories." },
        ],
      },
    ],
    render: ({ args }) => {
      const parsed = VizSpecSchema.safeParse(args);
      if (!parsed.success) {
        // Args may still be streaming in, or be malformed — show a placeholder.
        return (
          <div className="viz-card viz-loading">
            <span className="muted-caption">Preparing visualization…</span>
          </div>
        );
      }
      return <Visualization spec={parsed.data} />;
    },
  });

  return null;
}
