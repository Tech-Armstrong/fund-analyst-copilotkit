"use client";

import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { VIZ_COLORS, type VizSpec } from "@/lib/viz";

const AXIS_COLOR = "#6b7280";
const GRID_COLOR = "#e5e7eb";

const tooltipStyle = {
  background: "#ffffff",
  border: "1px solid #e3e6ea",
  borderRadius: 8,
  color: "#1f2430",
  fontSize: 12,
} as const;

/**
 * Renders fund-analysis data as a bar graph and/or pie chart.
 *
 * - Bar graph: one grouped bar per category, one colored bar per series.
 *   Ideal for time-series analysis (e.g. AUM trend over months) and
 *   multi-metric comparisons.
 * - Pie chart: composition of the first series across categories
 *   (e.g. holdings weight breakdown).
 */
export function Visualization({ spec }: { spec: VizSpec }) {
  const { title, categories, series, valueLabel } = spec;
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

  const showBar = chartType === "bar" || chartType === "both";
  const showPie = chartType === "pie" || chartType === "both";

  const metricLabel = (prefix: string) =>
    primary && series.length === 1
      ? `${prefix} — ${primary.name}${unit ? ` (${unit})` : ""}`
      : `${prefix}${unit ? ` — ${unit}` : ""}`;

  return (
    <div className="viz-card">
      {title && <div className="viz-title">{title}</div>}
      <div className={`viz-charts ${showBar && showPie ? "viz-charts-split" : ""}`}>
        {showBar && (
          <div className="viz-chart">
            <div className="viz-chart-label">{metricLabel("Bar")}</div>
            <ResponsiveContainer width="100%" height={260}>
              <BarChart data={barData} margin={{ top: 8, right: 12, left: 8, bottom: 4 }}>
                <CartesianGrid strokeDasharray="3 3" stroke={GRID_COLOR} />
                <XAxis
                  dataKey="category"
                  tick={{ fill: AXIS_COLOR, fontSize: 11 }}
                  stroke={GRID_COLOR}
                />
                <YAxis
                  tick={{ fill: AXIS_COLOR, fontSize: 11 }}
                  stroke={GRID_COLOR}
                  tickFormatter={(v) => formatNumber(v)}
                  width={56}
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
                    fill={VIZ_COLORS[idx % VIZ_COLORS.length]}
                    radius={[3, 3, 0, 0]}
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
