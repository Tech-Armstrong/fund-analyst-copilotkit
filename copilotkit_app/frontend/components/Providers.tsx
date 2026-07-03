"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import { CopilotKit, useCoAgent } from "@copilotkit/react-core";
import type { AgentState, TraceSnapshot } from "@/lib/types";
import { VisualizationTool } from "@/components/VisualizationTool";

export const AGENT_NAME = "fund_analyst";

// ----------------------------------------------------------------------------
// UI context: trace toggle + thread lifecycle (used for "Clear conversation")
// ----------------------------------------------------------------------------
interface AppUI {
  showTrace: boolean;
  setShowTrace: (v: boolean) => void;
  threadId: string;
  newThread: () => void;
}

const AppUIContext = createContext<AppUI | null>(null);

export function useAppUI(): AppUI {
  const ctx = useContext(AppUIContext);
  if (!ctx) throw new Error("useAppUI must be used within <Providers>");
  return ctx;
}

// ----------------------------------------------------------------------------
// Trace store: per-message snapshots derived from the AG-UI STATE_SNAPSHOT
// ----------------------------------------------------------------------------
interface TraceStore {
  snapshots: Record<string, TraceSnapshot>;
  latest: TraceSnapshot | null;
  state: AgentState | null;
}

const TraceStoreContext = createContext<TraceStore>({
  snapshots: {},
  latest: null,
  state: null,
});

export function useTraceStore(): TraceStore {
  return useContext(TraceStoreContext);
}

function genId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return Math.random().toString(36).slice(2);
}

/**
 * Lives INSIDE <CopilotKit>; reads the shared agent state and records a
 * snapshot per assistant message so the Trace panel can be shown under each
 * response (mirroring the per-message trace expander in app.py).
 */
function TraceCapture({
  setSnapshots,
  setLatest,
  setState,
}: {
  setSnapshots: React.Dispatch<
    React.SetStateAction<Record<string, TraceSnapshot>>
  >;
  setLatest: (s: TraceSnapshot | null) => void;
  setState: (s: AgentState | null) => void;
}) {
  const { state } = useCoAgent<AgentState>({ name: AGENT_NAME });

  useEffect(() => {
    if (!state) return;
    setState(state);

    const lastTurn = state.last_turn;
    const snapshot: TraceSnapshot = {
      commands: lastTurn?.commands ?? [],
      action: lastTurn?.action ?? "unknown",
      active_frames: state.active_frames ?? [],
      memory: state.memory ?? {},
    };
    setLatest(snapshot);

    if (lastTurn?.message_id) {
      setSnapshots((prev) => ({ ...prev, [lastTurn.message_id]: snapshot }));
    }
  }, [state, setSnapshots, setLatest, setState]);

  return null;
}

export function Providers({ children }: { children: React.ReactNode }) {
  const [threadId, setThreadId] = useState<string>(() => genId());
  const [showTrace, setShowTrace] = useState<boolean>(true);
  const [snapshots, setSnapshots] = useState<Record<string, TraceSnapshot>>({});
  const [latest, setLatest] = useState<TraceSnapshot | null>(null);
  const [state, setState] = useState<AgentState | null>(null);

  const newThread = useCallback(() => {
    setSnapshots({});
    setLatest(null);
    setState(null);
    setThreadId(genId());
  }, []);

  const uiValue = useMemo<AppUI>(
    () => ({ showTrace, setShowTrace, threadId, newThread }),
    [showTrace, threadId, newThread]
  );

  const traceValue = useMemo<TraceStore>(
    () => ({ snapshots, latest, state }),
    [snapshots, latest, state]
  );

  return (
    <AppUIContext.Provider value={uiValue}>
      <TraceStoreContext.Provider value={traceValue}>
        <CopilotKit
          runtimeUrl="/api/copilotkit"
          agent={AGENT_NAME}
          threadId={threadId}
        >
          <TraceCapture
            setSnapshots={setSnapshots}
            setLatest={setLatest}
            setState={setState}
          />
          <VisualizationTool />
          {children}
        </CopilotKit>
      </TraceStoreContext.Provider>
    </AppUIContext.Provider>
  );
}
