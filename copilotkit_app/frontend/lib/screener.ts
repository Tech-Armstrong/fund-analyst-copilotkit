// Shapes mirror the /screener/* endpoints in Test_backend/server.py, which
// pass MCP tool payloads through unchanged.

export const BACKEND_URL =
  process.env.NEXT_PUBLIC_DEEP_AGENT_URL ?? "http://127.0.0.1:8001";

/* ── Asset class ──────────────────────────────────────────────────────
   Mutual funds and Specialized Investment Funds are separate MCP servers
   with overlapping tool names over different universes, so every screener
   request carries which one it means. The backend never merges them. */

export type AssetClass = "mf" | "sif";

export interface AssetClassOption {
  value: AssetClass;
  label: string;
}

/** Mirrors /screener/capabilities — which tabs this server can drive. */
export interface Capabilities {
  asset_class: AssetClass;
  tabs: Record<string, { enabled: boolean; missing: string[] }>;
  benchmarks: boolean;
  search: boolean;
  error?: string | null;
}

/**
 * Capabilities are PROBED, not hardcoded: the SIF server is expected to
 * grow, so when it gains fund_risk_data the Risk tab lights up with no
 * frontend change. Used until the real probe resolves.
 */
export const ALL_TABS_ENABLED: Capabilities = {
  asset_class: "mf",
  tabs: {
    returns: { enabled: true, missing: [] },
    risk: { enabled: true, missing: [] },
    quartile: { enabled: true, missing: [] },
    scorecard: { enabled: true, missing: [] },
  },
  benchmarks: true,
  search: true,
};

export const PERIODS = ["1M", "3M", "6M", "1Y", "3Y", "5Y"] as const;
export const RISK_WINDOWS = ["1Y", "3Y", "5Y"] as const;

export interface ReturnsRow {
  scheme_code: string;
  scheme_name: string;
  fund_house: string | null;
  category: string;
  start_nav: number | null;
  end_nav: number | null;
  return_pct: number | null;
  cagr_pct: number | null;
  stale?: boolean;
  error?: string | null;
}

export interface IndexInfo {
  ticker: string;
  index_name: string;
  history_from?: string;
  history_to?: string;
}

/** Benchmark rows mirror the fund shapes so one table renders both. */
export interface BenchmarkReturnsRow {
  ticker: string;
  index_name: string;
  return_pct: number | null;
  cagr_pct: number | null;
  error?: string | null;
}

export interface BenchmarkRiskRow {
  ticker: string;
  index_name: string;
  std_dev_pct: number | null;
  sharpe_ratio: number | null;
  error?: string | null;
}

/** Shown first in the picker — the benchmarks funds are usually read against. */
export const COMMON_BENCHMARKS = [
  "NIFTY_50",
  "NIFTY_100",
  "NIFTY_500",
  "NIFTY_MIDCAP_100",
  "NIFTY_SMALLCAP_100",
];

export interface RiskRow {
  scheme_code: string;
  scheme_name: string | null;
  fund_house: string | null;
  std_dev_pct: number | null;
  sharpe_ratio: number | null;
  beta: number | null;
  max_drawdown_pct: number | null;
  calmar_ratio: number | null;
  benchmark_ticker?: string;
  error?: string | null;
}

/** Mirrors get_quartile_ranking's per-fund row (Test_backend/server.py). */
export interface QuartileRow {
  scheme_code: string;
  scheme_name: string;
  fund_house: string | null;
  category: string;
  return_pct: number | null;
  cagr_pct: number | null;
  rank: number | null;
  quartile: 1 | 2 | 3 | 4 | null;
  stale?: boolean;
  error?: string | null;
}

/* ── Scorecard (weighted multi-factor model) ───────────────────────────
   Mirrors Test_backend/scorecard.py, which ports the "Dashboard (All
   Categories)" workbook. Two of the workbook's parameters (Recovery Time,
   % Active Share) are not derivable from the MCP surface and are dropped;
   `dropped_parameters` carries them so the UI can say so. */

export const SCORECARD_WINDOWS = ["1Y", "3Y", "5Y"] as const;

export interface ScorecardParameter {
  key: string;
  label: string;
  group: "risk" | "performance" | "drawdown";
  higher_better: boolean;
}

export interface ScorecardGroup {
  key: string;
  label: string;
}

export interface DroppedParameter {
  label: string;
  sheet_weight: number;
  reason: string;
}

/** One parameter's contribution to a fund's composite score. */
export interface ParameterContribution {
  value: number | null;
  score: number | null;
  weight: number;
  contribution: number | null;
}

export interface ScorecardRow {
  scheme_code: string;
  scheme_name: string;
  fund_house: string | null;
  rank: number | null;
  /** 0–100 weighted composite; null when no parameter could be scored. */
  score: number | null;
  /** Share of total weight this fund could actually be scored on (1 = all). */
  coverage: number;
  group_scores: Record<string, number | null>;
  parameters: Record<string, ParameterContribution>;
  // Raw metric values, also surfaced for the detail columns.
  beta: number | null;
  relative_risk: number | null;
  sortino_ratio: number | null;
  downside_capture_pct: number | null;
  std_dev_pct: number | null;
  return_pct: number | null;
  relative_return_pct: number | null;
  alpha: number | null;
  upside_capture_pct: number | null;
  max_drawdown_pct: number | null;
  sharpe_ratio: number | null;
  cagr_pct: number | null;
  benchmark_ticker: string | null;
}

export interface ScorecardResponse {
  category: string;
  window: string;
  as_of?: string | null;
  risk_free_rate_pct?: number | null;
  benchmark_ticker?: string | null;
  benchmark_name?: string | null;
  benchmark_std_dev_pct?: number | null;
  benchmark_cagr_pct?: number | null;
  count: number;
  results: ScorecardRow[];
  parameters: ScorecardParameter[];
  groups: ScorecardGroup[];
  weights: Record<string, number>;
  normalized_weights: Record<string, number>;
  raw_weight_total: number;
  dropped_parameters: DroppedParameter[];
  error?: string | null;
}

/** Cadences get_fund_quartile_journey accepts, and useful period counts. */
export const JOURNEY_CADENCES = [
  { value: "month", label: "Monthly" },
  { value: "quarter", label: "Quarterly" },
  { value: "year", label: "Annual" },
] as const;
export const JOURNEY_PERIOD_COUNTS = [6, 12, 16, 24] as const;

/** One observation in a fund's quartile-rank history. */
export interface JourneyPoint {
  /** The calendar period ranked — "2026-Q3", "2026-09", or "2026". */
  period: string;
  return_pct: number | null;
  rank: number | null;
  quartile: 1 | 2 | 3 | 4 | null;
  peer_count: number | null;
  category_min: number | null;
  category_max: number | null;
  category_median: number | null;
}

/** Mirrors get_fund_quartile_journey's response (Test_backend/server.py). */
export interface QuartileJourney {
  scheme_code: string;
  scheme_name: string;
  category: string;
  cadence: string;
  count: number;
  points: JourneyPoint[];
  error?: string | null;
}

/**
 * One fund's classification in the category-wide insight panels — mirrors
 * quartile_insights.quartile_journeys()'s per-fund entries, plus the
 * scheme_name the backend folds in.
 */
export interface JourneyInsightEntry {
  scheme_code: string;
  scheme_name: string;
  history: (1 | 2 | 3 | 4 | null)[];
  periods: number;
  avg_quartile: number;
  pct_q1: number;
  top_share: number;
  bottom_share: number;
  crossings: number;
  balance: number;
}

/**
 * One fund's full multi-period row — drives the Quartile tab's main table.
 * `history`/`returns` run oldest→newest, same order as period_labels;
 * `rank`/`quartile`/`return_pct` are the LATEST period's, for sorting the
 * table the same way the old single-period get_quartile_ranking did.
 */
export interface QuartileFundRow {
  scheme_code: string;
  scheme_name: string;
  fund_house: string | null;
  history: (1 | 2 | 3 | 4 | null)[];
  returns: (number | null)[];
  rank: number | null;
  quartile: 1 | 2 | 3 | 4 | null;
  return_pct: number | null;
  error?: string | null;
}

/** One hit from /screener/search-funds — the custom-basket picker. */
export interface FundSearchHit {
  scheme_code: string;
  scheme_name: string;
  fund_house: string | null;
  category: string | null;
  score?: number;
}

/**
 * How many funds a custom basket may hold. Each one is a separate upstream
 * call, so the list is bounded; the backend enforces the same ceiling
 * (screener.CUSTOM_BASKET_MAX) since the endpoint is reachable without the UI.
 */
export const CUSTOM_BASKET_MAX = 15;

/**
 * Mirrors /screener/custom-quartiles. Shaped like QuartileInsights'
 * table half so one component renders both — but each fund's quartile is
 * ranked within ITS OWN category, which is why rows carry `category`.
 */
export interface CustomQuartiles {
  cadence: string;
  periods: number;
  period_labels: string[];
  all_funds: (QuartileFundRow & {
    category?: string | null;
    peer_count?: number | null;
  })[];
  count: number;
  error?: string | null;
}

/** Mirrors /screener/quartile-insights (Test_backend/server.py). */
export interface QuartileInsights {
  category: string;
  cadence: string;
  periods: number;
  /** Minimum ranked periods a fund needs to qualify for Consistent/Volatile
   *  — 4 for annual cadence, 6 otherwise (mirrors the reference engine). */
  min_periods: number;
  period_labels: string[];
  all_funds: QuartileFundRow[];
  consistent: JourneyInsightEntry[];
  volatile: JourneyInsightEntry[];
  best: JourneyInsightEntry[];
  worst: JourneyInsightEntry[];
  error?: string | null;
}
