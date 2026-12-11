"use client";

import { createContext, useContext, useEffect, useRef, type ReactNode } from "react";
import { CopilotPopup, useChatContext } from "@copilotkit/react-ui";
import { AssistantMessage } from "@/components/AssistantMessage";
import { RobotIcon } from "@/components/RobotIcon";
import { useBubbleClock } from "@/components/BubbleStub";

/**
 * The assistant as a chat bubble in the bottom-right corner of the landing
 * page. It shares the app's one CopilotKit conversation, so a chat started
 * here can be expanded into the full workspace without losing anything.
 */

const ExpandContext = createContext<() => void>(() => {});

function Launcher() {
  const { open, setOpen } = useChatContext();
  const clock = useBubbleClock();
  return (
    <button
      type="button"
      className={`fa-bubble${open ? " open" : ""}`}
      style={clock}
      onClick={() => setOpen(!open)}
      aria-label={open ? "Close the assistant" : "Ask Fund Analyst"}
      aria-expanded={open}
    >
      <RobotIcon className="fa-bubble-bot" />
      <svg className="fa-bubble-x" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M7 7l10 10M17 7 7 17" />
      </svg>
      {!open && <span className="fa-bubble-label">Ask the analyst</span>}
    </button>
  );
}

function Header() {
  const { setOpen } = useChatContext();
  const expand = useContext(ExpandContext);
  return (
    <div className="fa-pop-head">
      <div className="fa-pop-title">
        <span className="fa-pop-logo" aria-hidden="true">
          <svg viewBox="0 0 16 16">
            <rect x="2.5" y="8" width="2.6" height="5.5" rx="1" />
            <rect x="6.7" y="5" width="2.6" height="8.5" rx="1" />
            <rect x="10.9" y="2.5" width="2.6" height="11" rx="1" />
          </svg>
        </span>
        <div>
          <div className="fa-pop-name">Fund Analyst</div>
          <div className="fa-pop-status">Indian mutual funds · live data</div>
        </div>
      </div>
      <div className="fa-pop-actions">
        <button type="button" onClick={expand} aria-label="Open in full workspace" title="Open in full workspace">
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M14 4h6v6M20 4l-7 7M10 20H4v-6M4 20l7-7" />
          </svg>
        </button>
        <button type="button" onClick={() => setOpen(false)} aria-label="Close the assistant" title="Close">
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M6 12h12" />
          </svg>
        </button>
      </div>
    </div>
  );
}

/**
 * Opens the bubble when `signal` changes while it is on screen. The value it
 * mounts with is ignored, so coming back to the landing page (Home) finds
 * the bubble closed even after an earlier question opened it.
 */
function OpenOn({ signal, now }: { signal: number; now?: boolean }) {
  const { setOpen } = useChatContext();
  // `now`: the user asked for the bubble before its code had loaded.
  const seen = useRef(now ? Number.NaN : signal);
  useEffect(() => {
    if (signal === seen.current) return;
    seen.current = signal;
    setOpen(true);
  }, [signal, setOpen]);
  return null;
}

export function ChatBubble({
  openSignal,
  openOnMount,
  onReady,
  onOpen,
  onExpand,
  children,
}: {
  /** Bump to open the bubble, e.g. after asking from the hero. */
  openSignal: number;
  /** Open as soon as it mounts (it was asked for while still loading). */
  openOnMount?: boolean;
  /** Called once it is on screen (the landing's stand-in launcher can go). */
  onReady?: () => void;
  /** Called when the bubble opens, so its chat stays in the bubble. */
  onOpen: () => void;
  /** Move the conversation into the full chat workspace. */
  onExpand: () => void;
  children?: ReactNode;
}) {
  const readyRef = useRef(onReady);
  readyRef.current = onReady;
  useEffect(() => readyRef.current?.(), []);
  return (
    <ExpandContext.Provider value={onExpand}>
      <CopilotPopup
        className="fa-pop"
        Button={Launcher}
        Header={Header}
        AssistantMessage={AssistantMessage}
        // Collapse when the user clicks anywhere else on the page. (Asking
        // from the hero re-opens it: the close fires on mousedown, the
        // question is sent on the click that follows.)
        clickOutsideToClose
        onSetOpen={(open) => open && onOpen()}
        labels={{
          title: "Fund Analyst",
          initial:
            "Hi! Ask me to screen funds, compare them with their benchmark, check holdings, risk or overlap. I'll show my working.",
          placeholder: "Ask about mutual funds…",
        }}
      >
        <OpenOn signal={openSignal} now={openOnMount} />
        {children}
      </CopilotPopup>
    </ExpandContext.Provider>
  );
}
