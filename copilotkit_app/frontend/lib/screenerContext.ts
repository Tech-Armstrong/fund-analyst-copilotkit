// Describes the Screener's on-screen funds for CopilotKit v2's
// `useAgentContext`, which ships it in AG-UI's `context` field.
// Test_backend renders those entries into the prompt via `_context_block`.

import type {
  BenchmarkReturnsRow,
  BenchmarkRiskRow,
  ReturnsRow,
  RiskRow,
} from "@/lib/screener";

/** Rows beyond this are summarized rather than listed, to bound prompt size. */
const MAX_ROWS = 25;

export interface ScreenerContext {
  tab: "returns" | "risk";
  category: string;
  period: string;
  window: string;
  rows: (ReturnsRow | RiskRow)[];
  benchmarks: (BenchmarkReturnsRow | BenchmarkRiskRow)[];
  selected: string[];
  asOf: string | null;
}

const n = (v: number | null | undefined, d = 2) =>
  v === null || v === undefined || Number.isNaN(v) ? "n/a" : v.toFixed(d);

function returnsLine(r: ReturnsRow): string {
  return `${r.scheme_name} (${r.fund_house ?? "?"}, code ${r.scheme_code}): return ${n(r.return_pct)}%, CAGR ${n(r.cagr_pct)}, NAV ${n(r.start_nav)} → ${n(r.end_nav)}`;
}

function riskLine(r: RiskRow): string {
  return `${r.scheme_name ?? r.scheme_code} (${r.fund_house ?? "?"}, code ${r.scheme_code}): Sharpe ${n(r.sharpe_ratio)}, std dev ${n(r.std_dev_pct)}%, beta ${n(r.beta)}, max drawdown ${n(r.max_drawdown_pct)}%, Calmar ${n(r.calmar_ratio)}`;
}

function benchReturnsLine(b: BenchmarkReturnsRow): string {
  return `${b.index_name} (${b.ticker}): return ${n(b.return_pct)}%, CAGR ${n(b.cagr_pct)}`;
}

/* Beta, max drawdown and Calmar measure a fund against a benchmark, so the
   benchmark itself has no value for them — only these two are reported. */
function benchRiskLine(b: BenchmarkRiskRow): string {
  return `${b.index_name} (${b.ticker}): Sharpe ${n(b.sharpe_ratio)}, std dev ${n(b.std_dev_pct)}%`;
}

/**
 * Describe the funds in view (or explicitly ticked) for `useAgentContext`.
 * Returns an empty string when the table has nothing to report.
 */
export function buildContextValue(ctx: ScreenerContext): string {
  const { tab, category, period, window, rows, benchmarks, selected, asOf } =
    ctx;
  if (rows.length === 0 && benchmarks.length === 0) return "";

  const scope = tab === "returns" ? `period ${period}` : `window ${window}`;
  const sections: string[] = [];

  if (rows.length > 0) {
    const fmt = tab === "returns" ? returnsLine : riskLine;
    const hasSelection = selected.length > 0;
    const chosen = hasSelection
      ? rows.filter((r) => selected.includes(String(r.scheme_code)))
      : rows.slice(0, MAX_ROWS);

    if (chosen.length > 0) {
      const heading = hasSelection
        ? `${chosen.length} fund(s) selected from the ${category} screener (${tab} view, ${scope}):`
        : `Viewing the ${category} screener (${tab} view, ${scope}). Funds on screen${rows.length > MAX_ROWS ? ` (top ${MAX_ROWS} of ${rows.length}, ranked)` : ""}:`;
      sections.push(
        [heading, chosen.map((r) => `- ${fmt(r as never)}`).join("\n")].join(
          "\n"
        )
      );
    }
  }

  // Labelled separately so the agent compares funds *against* these rather
  // than treating them as more funds in the ranking.
  if (benchmarks.length > 0) {
    const fmt = tab === "returns" ? benchReturnsLine : benchRiskLine;
    sections.push(
      [
        `Benchmark indices the user is comparing against (same ${scope}):`,
        benchmarks.map((b) => `- ${fmt(b as never)}`).join("\n"),
      ].join("\n")
    );
  }

  if (sections.length === 0) return "";
  if (asOf) sections.push(`Data as of ${asOf}.`);
  return sections.join("\n\n");
}
