"use client";

// components/FundBasketPicker.tsx — search for funds and collect them into
// a basket, for the Quartile tab's Custom mode.
//
// The screener is category-scoped everywhere else: you pick LARGE CAP and
// see its funds ranked against each other. This is the escape hatch for
// "show me these particular funds", which may span categories.
//
// Searching is debounced rather than fired per keystroke — each query is a
// backend round trip to an MCP tool, and a fund name typed at speed would
// otherwise send a dozen requests whose answers are all thrown away but the
// last. Results are also raced: a slow early response must not overwrite a
// fast later one, so each request checks it is still the current one before
// setting state.

import { FundName, fundLabel } from "@/components/FundName";
import { useEffect, useRef, useState } from "react";
import { BACKEND_URL, CUSTOM_BASKET_MAX } from "@/lib/screener";
import type { FundSearchHit } from "@/lib/screener";

export function FundBasketPicker({
  basket,
  onAdd,
  onRemove,
  onClear,
  pending = [],
  loading = false,
  assetClass = "mf",
}: {
  basket: FundSearchHit[];
  onAdd: (fund: FundSearchHit) => void;
  onRemove: (schemeCode: string) => void;
  onClear: () => void;
  /** Scheme codes in the basket but not yet in the loaded table. Marked on
   *  the chip, so a fund being fetched is visible without blanking the
   *  rows that are already there. */
  pending?: string[];
  loading?: boolean;
  /** Search hits must come from the universe the screener is showing. */
  assetClass?: string;
}) {
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<FundSearchHit[]>([]);
  const [searching, setSearching] = useState(false);
  // A failed request and a genuinely empty result look identical to the
  // user otherwise — and "no funds match" is a lie when the endpoint is
  // down or missing, which sends people hunting for the wrong problem.
  const [searchError, setSearchError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement>(null);
  // Bumped per request; a response whose id is stale is discarded.
  const requestId = useRef(0);

  const full = basket.length >= CUSTOM_BASKET_MAX;

  useEffect(() => {
    const q = query.trim();
    if (q.length < 2) {
      setHits([]);
      setSearching(false);
      return;
    }
    setSearching(true);
    setSearchError(null);
    const id = ++requestId.current;
    const timer = setTimeout(async () => {
      try {
        const res = await fetch(
          `${BACKEND_URL}/screener/search-funds?q=${encodeURIComponent(q)}&limit=8&asset_class=${assetClass}`
        );
        if (id !== requestId.current) return; // a newer query has overtaken this
        if (!res.ok) {
          setHits([]);
          setSearchError(
            res.status === 404
              ? "Fund search isn't available — the backend needs restarting to pick up this endpoint."
              : `Search failed (${res.status}).`
          );
          return;
        }
        const data = await res.json();
        if (id !== requestId.current) return;
        if (data.error) {
          setHits([]);
          setSearchError(String(data.error));
          return;
        }
        setHits(Array.isArray(data.candidates) ? data.candidates : []);
      } catch (e) {
        if (id === requestId.current) {
          setHits([]);
          setSearchError(`Search failed: ${String(e)}`);
        }
      } finally {
        if (id === requestId.current) setSearching(false);
      }
    }, 250);
    return () => clearTimeout(timer);
  }, [query, assetClass]);

  // Click-away closes the result list. Without this it stays open over the
  // table after a pick, hiding the rows the pick was meant to produce.
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);

  const add = (hit: FundSearchHit) => {
    onAdd(hit);
    setQuery("");
    setHits([]);
    setOpen(false);
  };

  return (
    <div className="basket-picker">
      <div className="basket-search" ref={boxRef}>
        <input
          type="text"
          value={query}
          disabled={full}
          placeholder={
            full
              ? `Basket full (${CUSTOM_BASKET_MAX} funds)`
              : "Search funds by name — e.g. parag parikh, hdfc mid cap…"
          }
          onChange={(e) => {
            setQuery(e.target.value);
            setOpen(true);
          }}
          onFocus={() => setOpen(true)}
          aria-label="Search funds to add to the basket"
        />
        {open && query.trim().length >= 2 && (
          <div className="basket-results" role="listbox">
            {searching && <p className="basket-hint">Searching…</p>}
            {!searching && searchError && (
              <p className="basket-hint is-error">{searchError}</p>
            )}
            {!searching && !searchError && hits.length === 0 && (
              <p className="basket-hint">No funds match that name.</p>
            )}
            {hits.map((h) => {
              const already = basket.some((b) => b.scheme_code === h.scheme_code);
              return (
                <button
                  key={h.scheme_code}
                  type="button"
                  role="option"
                  aria-selected={already}
                  className="basket-result"
                  disabled={already}
                  onClick={() => add(h)}
                >
                  <span className="basket-result-name"><FundName name={h.scheme_name} code={h.scheme_code} /></span>
                  <span className="basket-result-meta">
                    {h.fund_house ?? "—"} · {h.category ?? "—"}
                    {already && " · already added"}
                  </span>
                </button>
              );
            })}
          </div>
        )}
      </div>

      {basket.length > 0 && (
        <div className="basket-chips">
          {basket.map((f) => (
            <span
              key={f.scheme_code}
              className={`basket-chip${
                pending.includes(f.scheme_code) && loading ? " is-pending" : ""
              }`}
              title={`${fundLabel(f.scheme_name, f.scheme_code)} · ${f.category ?? "—"}`}
            >
              <FundName name={f.scheme_name} code={f.scheme_code} />
              <button
                type="button"
                aria-label={`Remove ${fundLabel(f.scheme_name, f.scheme_code)}`}
                onClick={() => onRemove(f.scheme_code)}
              >
                ×
              </button>
            </span>
          ))}
          <button type="button" className="basket-clear" onClick={onClear}>
            Clear all
          </button>
        </div>
      )}
    </div>
  );
}
