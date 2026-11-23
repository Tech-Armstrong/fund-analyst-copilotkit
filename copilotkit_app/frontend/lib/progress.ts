// Live agent progress: the tool calls the deep agent makes while it works.
// Streamed by Test_backend/server.py as agent state ({ progress: {...} }) and
// returned with chat history (GET /chats/{id}/messages -> steps).

export interface ProgressStep {
  id: string;
  tool: string;
  args: Record<string, unknown>;
  status: "running" | "done" | "error";
  ms?: number | null;
  error?: string;
}

export interface PlanItem {
  content: string;
  status: "pending" | "in_progress" | "completed" | string;
}

export interface Progress {
  run_id?: string;
  /** "deep" when Deep research was on for this run. */
  mode?: string;
  /** The agent's / research subagent's todo list (write_todos). */
  plan?: PlanItem[];
  running: boolean;
  /** Set on the final snapshot: the answer message these steps belong to. */
  message_id?: string | null;
  elapsed_ms?: number;
  steps: ProgressStep[];
}

const LABELS: Record<string, string> = {
  search_funds: "Finding fund",
  get_fund_returns: "Fetching returns",
  get_fund_returns_between: "Fetching returns between dates",
  get_fund_rolling_returns: "Computing rolling returns",
  fund_risk_data: "Fetching risk metrics",
  get_portfolio_overlap: "Comparing portfolios",
  get_fund_holdings_profile: "Reading holdings",
  list_funds_with_holdings: "Listing funds with holdings",
  get_fund_nav_history: "Loading NAV history",
  get_fund_quartile_journey: "Tracing quartile history",
  get_quartile_ranking: "Ranking by quartile",
  get_category_returns: "Fetching category returns",
  list_funds_in_category: "Listing funds in category",
  list_categories: "Listing categories",
  get_index_returns: "Fetching index returns",
  get_index_returns_between: "Fetching index returns between dates",
  index_risk_data: "Fetching index risk",
  list_indices: "Listing indices",
  data_status: "Checking data freshness",
  annualise_returns: "Annualising returns",
  task: "Delegating to a sub-agent",
};

export function stepLabel(tool: string): string {
  if (LABELS[tool]) return LABELS[tool];
  if (tool.startsWith("recall_")) return "Checking memory";
  const words = tool.replace(/_/g, " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

// The one or two argument values that say what this step was about.
const KEY_ARGS = [
  "query",
  "fund_name",
  "fund_names",
  "category",
  "period",
  "window",
  "benchmark",
  "benchmark_ticker",
  "tickers",
  "description",
  "start_date",
  "end_date",
];

export function stepDetail(step: ProgressStep): string {
  const a = step.args ?? {};
  const parts: string[] = [];
  for (const k of KEY_ARGS) {
    const v = a[k];
    if (v == null || v === "") continue;
    parts.push(Array.isArray(v) ? v.join(", ") : String(v));
    if (parts.length === 2) break;
  }
  if (!parts.length) {
    const codes = a.scheme_codes ?? a.scheme_code;
    if (Array.isArray(codes)) parts.push(`${codes.length} fund${codes.length === 1 ? "" : "s"}`);
    else if (codes) parts.push(`scheme ${codes}`);
  }
  const text = parts.join(" · ");
  return text.length > 90 ? `${text.slice(0, 89)}…` : text;
}

export function formatMs(ms?: number | null): string {
  if (ms == null) return "";
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}
