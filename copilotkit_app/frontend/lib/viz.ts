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
  // Which chart(s) to draw. "line" for series over time, "both" renders a
  // bar graph + a pie chart.
  chartType: z.enum(["bar", "pie", "line", "both"]).optional(),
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

// Theme-aligned palette (the landing's): muted blue first, then olive,
// amber, rose, violet... readable on both the light and dark surfaces.
export const VIZ_COLORS = [
  "#5b79c9",
  "#6f8f52",
  "#c27a1f",
  "#b4548a",
  "#7a6bc4",
  "#3d8fd1",
  "#0f7c7b",
  "#8a6d3b",
  "#b85450",
  "#5f7d7a",
];

// Benchmark-like series (an index) are drawn dashed and neutral so the funds
// stand out against them.
export const BENCHMARK_RE = /\b(nifty|sensex|index|benchmark|tri|bse|nse)\b/i;
export const BENCHMARK_COLOR = "#8b94a3";
