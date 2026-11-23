export interface QuickAction {
  label: string;
  query: string;
  icon: string;
}

// Quick actions: each one is answerable from the mf-mcp tools.
export const QUICK_ACTIONS: QuickAction[] = [
  {
    label: "Screen Funds",
    query:
      "Screen large cap funds with 50% weight on 3m returns, 30% on alpha, 20% on beta",
    icon: "⌕",
  },
  {
    label: "Benchmark Compare",
    query: "Compare all mid cap funds with Nifty 500 over last 6 months",
    icon: "≋",
  },
  {
    label: "Fund Holdings",
    query: "Show me the current holdings of Axis Focused Fund",
    icon: "▤",
  },
  {
    label: "Risk Metrics",
    query:
      "Show the risk metrics (Sharpe, standard deviation, beta) of DSP Focused Fund",
    icon: "⤴",
  },
  {
    label: "Portfolio Overlap",
    query:
      "What stocks overlap between DSP Focused Fund and Axis Focused Fund",
    icon: "◐",
  },
  {
    label: "Rolling Returns",
    query:
      "Show the 3-year rolling returns of Kotak Midcap Fund, annualised (CAGR)",
    icon: "◷",
  },
  {
    label: "Quartile Journey",
    query: "How has Axis Focused Fund's quartile rank in its category moved over time?",
    icon: "✦",
  },
  {
    label: "Open Question",
    query: "Which fund has the highest Sharpe ratio in the last 1 year?",
    icon: "?",
  },
];
