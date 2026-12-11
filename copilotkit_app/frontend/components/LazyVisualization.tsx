"use client";

import dynamic from "next/dynamic";

/**
 * The chart component, loaded on first use: recharts is ~380 KB and only a
 * chat answer that draws a chart needs it.
 */
export const Visualization = dynamic(
  () => import("@/components/Visualization").then((m) => m.Visualization),
  { ssr: false, loading: () => <div className="viz-loading" aria-busy="true" /> }
);
