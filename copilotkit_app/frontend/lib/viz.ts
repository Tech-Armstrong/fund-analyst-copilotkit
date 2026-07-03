// Shared Zod schema for the visualization generative-UI tool.
//
// Following the "define once" idea: this schema is the single source of truth
// for both the TypeScript prop types (via z.infer) and the runtime validation
// of the arguments the agent (server.py) sends with the `render_visualization`
// tool call.

import { z } from "zod";

export const VizSeriesSchema = z.object({
  // Name of the metric, e.g. "AUM (Cr)" or "Weight (%)".
  name: z.string(),
  // Numeric values aligned 1:1 with `categories`.
  values: z.array(z.number()),
});

export const VizSpecSchema = z.object({
  // Optional heading shown above the charts.
  title: z.string().optional(),
  // Which chart(s) to draw. "both" renders a bar graph + a pie chart.
  chartType: z.enum(["bar", "pie", "both"]).optional(),
  // X-axis labels (for bar) / slice labels (for pie). For a time series these
  // are the time periods, e.g. ["Apr", "May", "Jun", ...].
  categories: z.array(z.string()).min(1),
  // One or more numeric series. A time series typically has one metric; a
  // comparison may have several.
  series: z.array(VizSeriesSchema).min(1),
  // Optional unit / axis label, e.g. "₹ Cr" or "%".
  valueLabel: z.string().optional(),
});

export type VizSeries = z.infer<typeof VizSeriesSchema>;
export type VizSpec = z.infer<typeof VizSpecSchema>;

// Theme-aligned palette (matches globals.css accent colors).
export const VIZ_COLORS = [
  "#58a6ff",
  "#bc8cff",
  "#3fb950",
  "#e3b341",
  "#f85149",
  "#79c0ff",
  "#56d364",
  "#d29922",
  "#ff7b72",
  "#a371f7",
];
