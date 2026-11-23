"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { MarketMascots } from "@/components/MarketMascots";
import { QUICK_ACTIONS } from "@/lib/types";

const ROTATING = [
  "Screen large cap funds by 3-year alpha",
  "Compare Kotak Midcap against NIFTY 500",
  "Where do HDFC and Axis focused funds overlap?",
  "Which category topped returns last quarter?",
];

/**
 * Full-bleed landing hero shown before the first message. Submitting hands
 * the query to the caller, which appends it via CopilotKit — once a message
 * exists the app swaps to the chat surface, so nothing here holds chat state.
 */
export function Landing({
  onSubmit,
  disabled,
  leaving,
}: {
  onSubmit: (query: string) => void;
  disabled?: boolean;
  leaving?: boolean;
}) {
  const [value, setValue] = useState("");
  const [placeholderIdx, setPlaceholderIdx] = useState(0);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const id = setInterval(
      () => setPlaceholderIdx((i) => (i + 1) % ROTATING.length),
      3800
    );
    return () => clearInterval(id);
  }, []);

  const submit = () => {
    const q = value.trim();
    if (!q || disabled) return;
    onSubmit(q);
  };

  return (
    <div className={`landing ${leaving ? "landing-leaving" : ""}`}>
      <div className="landing-field" aria-hidden="true" />
      <div className="landing-bloom" aria-hidden="true" />
      <MarketMascots />

      <div className="landing-inner">
        <h1 className="landing-title">
          Every fund question,
          <br />
          <span className="landing-title-accent">answered with data</span>
        </h1>

        <p className="landing-sub">
          Screening, benchmarks, holdings, overlap and risk — grounded in live
          NAV and portfolio data, not guesswork.
        </p>

        <div className="landing-input-card">
          <textarea
            ref={textareaRef}
            id="landing-query"
            className="landing-textarea"
            rows={2}
            value={value}
            disabled={disabled}
            placeholder={ROTATING[placeholderIdx]}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                submit();
              }
            }}
          />
          <div className="landing-input-foot">
            <span className="landing-hint">
              <kbd>Enter</kbd> to ask · <kbd>Shift</kbd>+<kbd>Enter</kbd> for a
              new line
            </span>
            <button
              className="landing-send"
              onClick={submit}
              disabled={disabled || !value.trim()}
              aria-label="Send query"
            >
              <span className="landing-send-arrow" aria-hidden="true" />
            </button>
          </div>
        </div>

        <div className="landing-chips">
          {/* Screening has a dedicated tabular view — the rest open the chat. */}
          <Link href="/screener" className="landing-chip">
            <span className="landing-chip-icon" aria-hidden="true">
              ⌕
            </span>
            Screen Funds
          </Link>
          {QUICK_ACTIONS.slice(1, 5).map((qa) => (
            <button
              key={qa.label}
              className="landing-chip"
              disabled={disabled}
              onClick={() => onSubmit(qa.query)}
              title={qa.query}
            >
              <span className="landing-chip-icon" aria-hidden="true">
                {qa.icon}
              </span>
              {qa.label}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
