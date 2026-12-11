"use client";

import { useMemo, useRef, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { BENCHMARK_COLOR, BENCHMARK_RE, VIZ_COLORS, type VizSpec } from "@/lib/viz";
import { chartCardToPng, copyPngToClipboard, downloadBlob } from "@/lib/chartImage";
import { plainCell, questionSlug } from "@/lib/mdTables";

type Flash = { which: "png" | "copy"; ok: boolean } | null;

const TICK_MAX_CHARS = 26;

/** "Axis Large Cap Fund - Regular - Growth" -> "Axis Large Cap": drop the plan
 *  / option suffix and the word "Fund", then cap the length. Axis only - the
 *  tooltip keeps the full name. */
export function shortCategory(name: string): string {
  let t = String(name)
    // Plan / option suffix, with or without a dash: "- Regular - Growth",
    // "Regular Plan Growth", "(Direct) IDCW", ...
    .replace(/[\s\-–(]+(regular|direct)\b.*$/i, "")
    .replace(/[\s\-–(]+(growth|idcw|dividend)\b.*$/i, "")
    .replace(/\bfund\b/gi, "")
    .replace(/\s{2,}/g, " ")
    .trim();
  if (!t) t = String(name);
  return t.length > TICK_MAX_CHARS ? `${t.slice(0, TICK_MAX_CHARS - 1).trimEnd()}…` : t;
}

/** Bar-chart x-axis label: shortened, slanted when space is tight, with the
 *  full name as a native tooltip. */
function CategoryTick(props: {
  x?: number;
  y?: number;
  payload?: { value: string };
  angled: boolean;
}) {
  const { x = 0, y = 0, payload, angled } = props;
  const full = String(payload?.value ?? "");
  return (
    <g transform={`translate(${x},${y})`}>
      <text
        dy={angled ? 8 : 14}
        textAnchor={angled ? "end" : "middle"}
        transform={angled ? "rotate(-28)" : undefined}
        fill={AXIS_COLOR}
        fontSize={11}
      >
        <title>{full}</title>
        {shortCategory(full)}
      </text>
    </g>
  );
}

/** PNG download + copy-to-clipboard circles, shown on hover above the card. */
function ChartActions({ cardRef, title }: { cardRef: React.RefObject<HTMLDivElement | null>; title?: string }) {
  const [flash, setFlash] = useState<Flash>(null);
  const show = (f: Flash) => {
    setFlash(f);
    setTimeout(() => setFlash(null), 1600);
  };
  const run = async (which: "png" | "copy") => {
    const card = cardRef.current;
    if (!card) return;
    try {
      const png = await chartCardToPng(card);
      if (which === "png") downloadBlob(png, `${questionSlug(title || "") || "fund-analyst-chart"}.png`);
      else await copyPngToClipboard(png);
      show({ which, ok: true });
    } catch {
      show({ which, ok: false });
    }
  };
  const mark = (which: "png" | "copy") =>
    flash?.which === which ? (flash.ok ? "✓" : "!") : null;
  return (
    <div className="dtable-fab" role="group" aria-label="Save chart">

      <button onClick={() => run("png")} title="Download chart as PNG">
        {mark("png") ?? "PNG"}
      </button>
      <button
        onClick={() => run("copy")}
        title={flash?.which === "copy" && !flash.ok ? "Copy failed - use PNG instead" : "Copy chart image"}
        aria-label="Copy chart image"
      >
        {mark("copy") ?? (
          <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
            <rect x="5" y="5" width="9" height="9" rx="1.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
            <path d="M3.5 11H3a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1h7a1 1 0 0 1 1 1v.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
          </svg>
        )}
      </button>
    </div>
  );
}

const AXIS_COLOR = "#6b7280";
const GRID_COLOR = "#e5e7eb";

const tooltipStyle = {
  background: "var(--panel-raised)",
  border: "1px solid var(--border)",
  borderRadius: 8,
  color: "var(--text)",
  fontSize: 12,
} as const;

/**
 * Renders fund-analysis data as a line chart, bar graph and/or pie chart.
 * Animation is off: the chat re-renders on every live-progress update, and
 * Recharts would replay the draw-in each time.
 *
 * - Line chart: one line per series over time (NAV, rolling returns); a
 *   benchmark series (Nifty, Sensex, ...) is dashed grey.
 *
 * - Bar graph: one grouped bar per category, one colored bar per series.
 *   Ideal for time-series analysis (e.g. AUM trend over months) and
 *   multi-metric comparisons.
 * - Pie chart: composition of the first series across categories
 *   (e.g. holdings weight breakdown).
 */
// Bar charts show this many categories at a time; more pages via the pager.
const PAGE_SIZE = 10;

/** A round upper bound for the y-axis, so every page shares one scale. */
function niceMax(v: number): number {
  if (v <= 0) return 0;
  const step = 10 ** Math.floor(Math.log10(v)) / 2;
  return Math.ceil(v / step) * step;
}

/** Round ticks covering [lo, hi]: steps of 1, 2, 2.5 or 5 x 10^k, ~4-6 ticks. */
function niceTicks(lo: number, hi: number): number[] {
  const span = hi - lo;
  if (span <= 0) return [lo];
  const raw = span / 4;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((st) => st >= raw) ?? raw;
  const out: number[] = [];
  for (let t = Math.floor(lo / step) * step; t <= hi + step * 1e-9; t += step) {
    out.push(Number(t.toFixed(10)));
  }
  return out;
}

export function Visualization({ spec: raw }: { spec: VizSpec }) {
  // Older saved charts may carry markdown from the table they came from.
  const spec = useMemo<VizSpec>(
    () => ({
      ...raw,
      title: raw.title ? plainCell(raw.title) : raw.title,
      categories: raw.categories.map((c) => plainCell(String(c))),
      series: raw.series.map((s) => ({ ...s, name: plainCell(s.name) })),
    }),
    [raw]
  );
  const { title, valueLabel } = spec;
  const cardRef = useRef<HTMLDivElement>(null);

  // ---- paging (bar charts only; lines are fine with many points) ----
  const total = spec.categories.length;
  const pageable =
    (spec.chartType ?? "both") !== "line" && (spec.chartType ?? "both") !== "pie" && total > PAGE_SIZE;
  const pages = Math.ceil(total / PAGE_SIZE);
  const [page, setPage] = useState(0);
  const [showAll, setShowAll] = useState(false);
  const from = pageable && !showAll ? page * PAGE_SIZE : 0;
  const to = pageable && !showAll ? Math.min(from + PAGE_SIZE, total) : total;
  const categories = spec.categories.slice(from, to);
  const series = spec.series.map((s) => ({ ...s, values: s.values.slice(from, to) }));
  // One y-axis for every page, from the full data.
  const allValues = spec.series.flatMap((s) => s.values);
  const yDomain: [number, number] | undefined = pageable
    ? [Math.min(0, -niceMax(-Math.min(0, ...allValues))), niceMax(Math.max(0, ...allValues))]
    : undefined;
  const yTicks = yDomain ? niceTicks(yDomain[0], yDomain[1]) : undefined;
  // Stretch the domain to the last tick so the top tick is never cut off.
  if (yDomain && yTicks?.length) {
    yDomain[0] = Math.min(yDomain[0], yTicks[0]);
    yDomain[1] = Math.max(yDomain[1], yTicks[yTicks.length - 1]);
  }
  const chartType = spec.chartType ?? "both";

  const unit = valueLabel?.trim();
  const unitSuffix = unit ? ` ${unit}` : "";

  const formatNumber = (v: number | string) => {
    const n = typeof v === "number" ? v : Number(v);
    if (!Number.isFinite(n)) return String(v);
    return n.toLocaleString(undefined, { maximumFractionDigits: 2 });
  };
  const withUnit = (v: number | string) => `${formatNumber(v)}${unitSuffix}`;

  // Bar chart wants row-objects: { category, <seriesName>: value, ... }
  const barData = categories.map((cat, i) => {
    const row: Record<string, string | number> = { category: cat };
    for (const s of series) {
      row[s.name] = s.values[i] ?? 0;
    }
    return row;
  });

  // Pie chart visualizes the composition of the first series.
  const primary = series[0];
  const pieData = categories.map((cat, i) => ({
    name: cat,
    value: Math.abs(primary?.values[i] ?? 0),
  }));
  const pieTotal = pieData.reduce((sum, d) => sum + d.value, 0) || 1;

  // Slant the bar labels when they would collide side by side.
  const shortLabels = categories.map(shortCategory);
  const longest = Math.max(0, ...shortLabels.map((l) => l.length));
  const angled = categories.length > 6 || (categories.length > 3 && longest > 12) || longest > 18;
  // Slanted text at -28deg needs ~sin(28deg) of its length in height.
  const axisHeight = angled ? Math.min(18 + longest * 3.1, 96) : 30;

  const showLine = chartType === "line";
  const showBar = chartType === "bar" || chartType === "both";
  const showPie = chartType === "pie" || chartType === "both";

  const metricLabel = (prefix: string) =>
    primary && series.length === 1
      ? `${prefix} — ${primary.name}${unit ? ` (${unit})` : ""}`
      : `${prefix}${unit ? ` — ${unit}` : ""}`;

  return (
    <div className="viz-card" ref={cardRef}>
      <ChartActions cardRef={cardRef} title={title} />
      <div className="viz-head">
        {title && <div className="viz-title">{title}</div>}
        {pageable && (
          <div className="viz-pager" role="group" aria-label="Chart pages">
            {!showAll && (
              <>
                <button
                  onClick={() => setPage((p) => Math.max(0, p - 1))}
                  disabled={page === 0}
                  aria-label="Previous 10"
                >
                  ‹
                </button>
                <span className="viz-pager-range">
                  {from + 1}–{to} of {total}
                </span>
                <button
                  onClick={() => setPage((p) => Math.min(pages - 1, p + 1))}
                  disabled={page >= pages - 1}
                  aria-label="Next 10"
                >
                  ›
                </button>
              </>
            )}
            <button className="viz-pager-all" onClick={() => setShowAll((v) => !v)}>
              {showAll ? "Show 10" : `Show all ${total}`}
            </button>
          </div>
        )}
      </div>
      <div className={`viz-charts ${showBar && showPie ? "viz-charts-split" : ""}`}>
        {showLine && (
          <div className="viz-chart">
            <div className="viz-chart-label">{metricLabel("Trend")}</div>
            <ResponsiveContainer width="100%" height={280}>
              <LineChart data={barData} margin={{ top: 8, right: 16, left: 8, bottom: 4 }}>
                <CartesianGrid strokeDasharray="3 3" stroke={GRID_COLOR} vertical={false} />
                <XAxis
                  dataKey="category"
                  tick={{ fill: AXIS_COLOR, fontSize: 11 }}
                  stroke={GRID_COLOR}
                  minTickGap={16}
                />
                <YAxis
                  tick={{ fill: AXIS_COLOR, fontSize: 11 }}
                  stroke={GRID_COLOR}
                  tickFormatter={(v) => formatNumber(v)}
                  width={56}
                  domain={["auto", "auto"]}
                />
                <Tooltip
                  contentStyle={tooltipStyle}
                  formatter={(value, name) => [withUnit(value as number), name]}
                />
                {series.length > 1 && (
                  <Legend wrapperStyle={{ fontSize: 12, color: AXIS_COLOR }} />
                )}
                {(() => {
                  let fundIdx = 0;
                  return series.map((s) => {
                    const bench = series.length > 1 && BENCHMARK_RE.test(s.name);
                    const color = bench ? BENCHMARK_COLOR : VIZ_COLORS[fundIdx++ % VIZ_COLORS.length];
                    return (
                      <Line
                        key={s.name}
                        type="monotone"
                        dataKey={s.name}
                        stroke={color}
                        strokeWidth={bench ? 1.6 : 2.2}
                        strokeDasharray={bench ? "5 4" : undefined}
                        dot={categories.length <= 24 ? { r: 2.5 } : false}
                        activeDot={{ r: 4 }}
                        isAnimationActive={false}
                      />
                    );
                  });
                })()}
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}

        {showBar && (
          <div className="viz-chart">
            <div className="viz-chart-label">{metricLabel("Bar")}</div>
            <ResponsiveContainer width="100%" height={260 + (angled ? axisHeight - 30 : 0)}>
              <BarChart data={barData} margin={{ top: 8, right: 12, left: angled ? 24 : 8, bottom: 4 }}>
                <CartesianGrid strokeDasharray="3 3" stroke={GRID_COLOR} />
                <XAxis
                  dataKey="category"
                  // Every bar gets its label (no auto-skipping of long names).
                  interval={0}
                  height={axisHeight}
                  tick={<CategoryTick angled={angled} />}
                  stroke={GRID_COLOR}
                />
                <YAxis
                  tick={{ fill: AXIS_COLOR, fontSize: 11 }}
                  stroke={GRID_COLOR}
                  tickFormatter={(v) => formatNumber(v)}
                  width={56}
                  domain={yDomain ?? [0, "auto"]}
                  ticks={yTicks}
                  label={
                    unit
                      ? {
                          value: unit,
                          angle: -90,
                          position: "insideLeft",
                          fill: AXIS_COLOR,
                          fontSize: 11,
                          style: { textAnchor: "middle" },
                        }
                      : undefined
                  }
                />
                <Tooltip
                  contentStyle={tooltipStyle}
                  cursor={{ fill: "rgba(37,99,235,0.08)" }}
                  formatter={(value, name) => [withUnit(value as number), name]}
                />
                {series.length > 1 && (
                  <Legend wrapperStyle={{ fontSize: 12, color: AXIS_COLOR }} />
                )}
                {series.map((s, idx) => (
                  <Bar
                    key={s.name}
                    dataKey={s.name}
                    fill={
                      series.length > 1 && BENCHMARK_RE.test(s.name)
                        ? BENCHMARK_COLOR
                        : VIZ_COLORS[idx % VIZ_COLORS.length]
                    }
                    radius={[3, 3, 0, 0]}
                    isAnimationActive={false}
                  />
                ))}
              </BarChart>
            </ResponsiveContainer>
          </div>
        )}

        {showPie && (
          <div className="viz-chart">
            <div className="viz-chart-label">{metricLabel("Pie")}</div>
            <ResponsiveContainer width="100%" height={280}>
              <PieChart>
                <Pie
                  data={pieData}
                  dataKey="value"
                  nameKey="name"
                  cx="50%"
                  cy="50%"
                  outerRadius={90}
                  innerRadius={42}
                  paddingAngle={2}
                  isAnimationActive={false}
                  stroke="#ffffff"
                  label={(entry) => withUnit((entry as { value: number }).value)}
                  labelLine={true}
                >
                  {pieData.map((_, idx) => (
                    <Cell key={idx} fill={VIZ_COLORS[idx % VIZ_COLORS.length]} />
                  ))}
                </Pie>
                <Tooltip
                  contentStyle={tooltipStyle}
                  formatter={(value, name) => [
                    `${withUnit(value as number)} (${(
                      (Number(value) / pieTotal) *
                      100
                    ).toFixed(1)}% of shown)`,
                    name,
                  ]}
                />
                <Legend wrapperStyle={{ fontSize: 11, color: AXIS_COLOR }} />
              </PieChart>
            </ResponsiveContainer>
          </div>
        )}
      </div>
    </div>
  );
}
