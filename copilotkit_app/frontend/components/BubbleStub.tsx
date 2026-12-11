"use client";

import { useState, type CSSProperties } from "react";
import { RobotIcon } from "@/components/RobotIcon";

/**
 * Pins the real launcher's float / halo / blink animations to the page's
 * clock. The stand-in below is server-rendered, so its animations already
 * start with the page; with this the real launcher that replaces it is at
 * the same point of the float and the swap is invisible.
 */
export function useBubbleClock(): CSSProperties {
  const [style] = useState(
    () => ({ "--fa-t0": `${(-performance.now() / 1000).toFixed(3)}s` }) as CSSProperties
  );
  return style;
}

/**
 * A stand-in for the chat bubble's launcher, identical to the real one. The
 * real bubble brings the whole chat UI with it (~800 KB of JavaScript), so
 * the landing page shows this and loads the chat once the page is idle, or
 * as soon as the pointer heads for the button.
 */
export function BubbleStub({ onOpen, onWarm }: { onOpen: () => void; onWarm: () => void }) {
  return (
    <div className="copilotKitPopup fa-pop">
      <button
        type="button"
        className="fa-bubble"
        onClick={onOpen}
        onPointerEnter={onWarm}
        onFocus={onWarm}
        aria-label="Ask Fund Analyst"
        aria-expanded={false}
      >
        <RobotIcon className="fa-bubble-bot" />
        <span className="fa-bubble-label">Ask the analyst</span>
      </button>
    </div>
  );
}
