// Shapes mirror the STATE_SNAPSHOT emitted by the FastAPI backend (server.py),
// which forwards ConversationControlLayer.get_debug_info().

export interface CommandTuple extends Array<unknown> {
  0: string; // command type, e.g. "StartTask"
  1: Record<string, unknown>; // params
}

export interface ActiveFrame {
  task: string;
  status: string;
  slots: Record<string, unknown>;
  missing: string[];
}

export interface MemoryInfo {
  has_memory?: boolean;
  total_messages?: number;
  has_summary?: boolean;
  summary?: string | null;
}

export interface LastTurn {
  commands: CommandTuple[];
  action: string;
  message_id: string;
}

// The full agent state shared via AG-UI -> useCoAgent.
export interface AgentState {
  last_turn?: LastTurn;
  active_frames?: ActiveFrame[];
  completed_count?: number;
  memory?: MemoryInfo;
  stack_summary?: string;
}

// A per-message snapshot used to render the Trace panel under a response.
export interface TraceSnapshot {
  commands: CommandTuple[];
  action: string;
  active_frames: ActiveFrame[];
  memory: MemoryInfo;
}

export interface QuickAction {
  label: string;
  query: string;
}

// The 8 quick actions ported from the Streamlit app (app.py).
export const QUICK_ACTIONS: QuickAction[] = [
  {
    label: "Screen Funds",
    query:
      "Screen large cap funds with 50% weight on 3m returns, 30% on alpha, 20% on beta",
  },
  {
    label: "Benchmark Compare",
    query: "Compare all mid cap funds with Nifty 500 over last 6 months",
  },
  {
    label: "Fund Holdings",
    query: "Show me the current holdings of Axis Focused Fund",
  },
  {
    label: "AUM Trend",
    query:
      "What is the AUM trend of DSP Focused Fund for the past 6 months",
  },
  {
    label: "Portfolio Overlap",
    query:
      "What stocks overlap between DSP Focused Fund and Axis Focused Fund",
  },
  {
    label: "Holding Periods",
    query: "Show holding periods for all stocks in Kotak Mid Cap Fund",
  },
  {
    label: "New Holdings",
    query: "What are the newly added holdings in Axis Focused Fund",
  },
  {
    label: "Open Question",
    query: "Which fund has the highest Sharpe ratio in the last 1 year?",
  },
];
