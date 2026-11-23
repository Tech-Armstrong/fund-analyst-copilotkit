"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { COMMON_BENCHMARKS, type IndexInfo } from "@/lib/screener";

/**
 * Multi-select for benchmark indices.
 *
 * A native <select multiple> is unusable for 109 options, so this is a
 * searchable dropdown of checkboxes with the handful of indices funds are
 * normally read against (NIFTY 50/100/500, Midcap, Smallcap) pinned first.
 */
export function BenchmarkPicker({
  indices,
  selected,
  onChange,
}: {
  indices: IndexInfo[];
  selected: string[];
  onChange: (tickers: string[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onEsc);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onEsc);
    };
  }, [open]);

  const ordered = useMemo(() => {
    const rank = (t: string) => {
      const i = COMMON_BENCHMARKS.indexOf(t);
      return i === -1 ? COMMON_BENCHMARKS.length : i;
    };
    const q = query.trim().toLowerCase();
    return indices
      .filter(
        (i) =>
          !q ||
          i.index_name.toLowerCase().includes(q) ||
          i.ticker.toLowerCase().includes(q)
      )
      .sort(
        (a, b) =>
          rank(a.ticker) - rank(b.ticker) ||
          a.index_name.localeCompare(b.index_name)
      );
  }, [indices, query]);

  const toggle = (ticker: string) =>
    onChange(
      selected.includes(ticker)
        ? selected.filter((t) => t !== ticker)
        : [...selected, ticker]
    );

  const label =
    selected.length === 0
      ? "None"
      : selected.length === 1
        ? indices.find((i) => i.ticker === selected[0])?.index_name ??
          selected[0]
        : `${selected.length} selected`;

  return (
    <div className="screener-field bench" ref={rootRef}>
      <span>Benchmarks</span>
      <button
        type="button"
        className={`bench-trigger ${open ? "is-open" : ""}`}
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-haspopup="listbox"
      >
        <span className={selected.length ? "" : "bench-none"}>{label}</span>
        <span className="chev" aria-hidden="true" />
      </button>

      {open && (
        <div className="bench-pop" role="listbox" aria-label="Benchmark indices">
          <input
            id="benchmark-search"
            className="bench-search"
            value={query}
            placeholder="Search 109 indices…"
            autoComplete="off"
            onChange={(e) => setQuery(e.target.value)}
          />

          <div className="bench-list">
            {ordered.length === 0 && (
              <p className="bench-empty">No index matches “{query}”</p>
            )}
            {ordered.map((idx, i) => {
              const isCommon = COMMON_BENCHMARKS.includes(idx.ticker);
              const prevCommon =
                i > 0 && COMMON_BENCHMARKS.includes(ordered[i - 1].ticker);
              return (
                <div key={idx.ticker}>
                  {!isCommon && prevCommon && !query && (
                    <p className="bench-divider">All indices</p>
                  )}
                  <label className="bench-item">
                    <input
                      type="checkbox"
                      id={`bench-${idx.ticker}`}
                      checked={selected.includes(idx.ticker)}
                      onChange={() => toggle(idx.ticker)}
                    />
                    <span className="bench-name">{idx.index_name}</span>
                  </label>
                </div>
              );
            })}
          </div>

          {selected.length > 0 && (
            <button className="bench-clear" onClick={() => onChange([])}>
              Clear all
            </button>
          )}
        </div>
      )}
    </div>
  );
}
