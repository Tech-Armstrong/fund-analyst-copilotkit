"use client";

import { FundName, fundLabel } from "@/components/FundName";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { ThemeToggle } from "@/components/ThemeToggle";
import { ScreenerChat } from "@/components/ScreenerChat";
import { BenchmarkPicker } from "@/components/BenchmarkPicker";
import { DownloadButton } from "@/components/DownloadButton";
import { FundBasketPicker } from "@/components/FundBasketPicker";
import type {
  BenchmarkReturnsRow,
  BenchmarkRiskRow,
  IndexInfo,
  JourneyInsightEntry,
  JourneyPoint,
  QuartileFundRow,
  QuartileInsights,
  QuartileJourney,
  ScorecardResponse,
  ScorecardRow,
  CustomQuartiles,
  FundSearchHit,
  AssetClass,
  AssetClassOption,
  Capabilities,
} from "@/lib/screener";
import {
  ALL_TABS_ENABLED,
  BACKEND_URL,
  JOURNEY_CADENCES,
  JOURNEY_PERIOD_COUNTS,
  CUSTOM_BASKET_MAX,
  PERIODS,
  RISK_WINDOWS,
  SCORECARD_WINDOWS,
  type ReturnsRow,
  type RiskRow,
} from "@/lib/screener";
import type { SheetSpec } from "@/lib/xlsx";

// "quartile" and "scorecard" are local, display-only tabs: their rows are
// never folded into ScreenerContext/buildContextValue below, so the Screener
// Agent only ever sees "returns" and "risk" via useAgentContext.
type Tab = "returns" | "risk" | "quartile" | "scorecard";

/** Rendered in this order; `key` must match the /screener/capabilities keys. */
const TABS: { key: Tab; label: string }[] = [
  { key: "returns", label: "Returns" },
  { key: "risk", label: "Risk" },
  { key: "quartile", label: "Quartile" },
  { key: "scorecard", label: "Scorecard" },
];

const NUM = (v: number | null | undefined, digits = 2) =>
  v === null || v === undefined || Number.isNaN(v) ? "—" : v.toFixed(digits);

/**
 * The categories that get their own badge on the Quartile tab, in the order
 * they appear. Everything else in list_categories (~60 of them, mostly
 * sectoral/thematic and debt) stays in the dropdown beside them.
 *
 * Values must match the backend's category strings EXACTLY — they are sent
 * straight to /screener/quartile-insights as the `category` param. The label
 * is only what the badge reads, shortened where the real name is too long to
 * sit in a row of buttons.
 */
/**
 * Sentinel `category` value for the hand-picked basket. Not a real backend
 * category — the "&" makes it impossible to collide with one of the ~60 real
 * names, so the badges, the Other dropdown and every `category ===` check
 * keep working unchanged.
 */
const CUSTOM_CATEGORY = "&CUSTOM";

const QUARTILE_MAIN_CATEGORIES: { value: string; label: string }[] = [
  { value: "LARGE CAP", label: "Large Cap" },
  { value: "LARGE & MID CAP", label: "Large & Mid" },
  { value: "MID CAP", label: "Mid Cap" },
  { value: "SMALL CAP", label: "Small Cap" },
  { value: "FLEXI CAP", label: "Flexi Cap" },
  { value: "BALANCED ADVANTAGE", label: "Balanced Advantage" },
  { value: "MULTI ASSET ALLOCATION", label: "Multi Asset" },
  { value: "MULTI CAP", label: "Multi Cap" },
  { value: "FOCUSED", label: "Focused" },
  { value: "VALUE", label: "Value" },
];

const quartilePillClass = (q: number | null | undefined) =>
  q === 1 || q === 2 || q === 3 || q === 4 ? `q-pill q-pill-${q}` : "q-pill q-pill-nil";

export default function ScreenerPage() {
  const [tab, setTab] = useState<Tab>("returns");
  // Which universe the screener is looking at. Threaded into every request
  // rather than switched globally on the backend, so the two asset classes
  // stay independently cached and one user's choice cannot affect another's.
  const [assetClass, setAssetClass] = useState<AssetClass>("mf");
  const [assetClasses, setAssetClasses] = useState<AssetClassOption[]>([]);
  // Probed from the server's live tool list, not hardcoded — SIF is expected
  // to gain tools, and the tabs should light up on their own when it does.
  const [caps, setCaps] = useState<Capabilities>(ALL_TABS_ENABLED);
  // True from the instant the asset class changes until the new universe's
  // category list has arrived. While set, the data fetches hold off: the
  // `category` in state still belongs to the OLD universe and any request
  // built from it is guaranteed to fail.
  const [switchingAsset, setSwitchingAsset] = useState(false);
  const [categories, setCategories] = useState<string[]>([]);
  const [category, setCategory] = useState("LARGE CAP");
  const [period, setPeriod] = useState("1Y");
  const [window, setWindow] = useState("3Y");
  // Quartile-only: the per-period table vs the category-wide insight
  // panels — a toggle rather than separate tabs, since both read the same
  // one fetch.
  const [quartileView, setQuartileView] = useState<"table" | "insights">("table");

  // Clicking a fund's name in the Quartile tab pops up its trend instead of
  // adding a separate view/tab — journeyFund holds who the popup is for
  // (null = closed), and the fetched series is cached per scheme_code so
  // re-opening the same fund doesn't re-fetch.
  const [journeyFund, setJourneyFund] = useState<{ code: string; name: string } | null>(null);
  const [journeyCadence, setJourneyCadence] = useState("quarter");
  const [journeyPeriods, setJourneyPeriods] = useState(12);
  const [journeys, setJourneys] = useState<Record<string, QuartileJourney>>({});
  const [journeyLoading, setJourneyLoading] = useState(false);
  const [journeyError, setJourneyError] = useState<string | null>(null);

  // The whole Quartile tab — the table and insight panels alike — is
  // driven by ONE fetch, in the same 3 preset modes as the reference
  // mf-research-qr dashboard's Quartile Ranking tab (Monthly / Quarterly /
  // Annual). Each mode is a (cadence, periods) pair; the periods are
  // CALENDAR months/quarters/years, matching that dashboard exactly.
  // Fetched eagerly whenever the tab is on a new category/mode
  // (Test_backend caches the assembled result per combination, so repeat
  // visits are instant; the first visit to a new one can take ~45s).
  const QUARTILE_MODES = {
    monthly: { cadence: "month", periods: 13, label: "Monthly" },
    quarterly: { cadence: "quarter", periods: 13, label: "Quarterly" },
    annual: { cadence: "year", periods: 6, label: "Annual" },
  } as const;
  const [quartileMode, setQuartileMode] = useState<keyof typeof QUARTILE_MODES>("quarterly");
  const quartileCadence = QUARTILE_MODES[quartileMode].cadence;
  const quartilePeriods = QUARTILE_MODES[quartileMode].periods;
  const [insights, setInsights] = useState<QuartileInsights | null>(null);
  const [insightsLoading, setInsightsLoading] = useState(false);
  const [insightsError, setInsightsError] = useState<string | null>(null);

  // Custom basket — the Quartile tab's escape hatch from category scoping.
  // `CUSTOM_CATEGORY` is a sentinel in `category`, not a real backend
  // category, so every existing "which category am I on" check keeps
  // working without a second piece of state to hold in sync.
  const [basket, setBasket] = useState<FundSearchHit[]>([]);
  const [custom, setCustom] = useState<CustomQuartiles | null>(null);
  const [customLoading, setCustomLoading] = useState(false);
  const [customError, setCustomError] = useState<string | null>(null);
  const isCustom = category === CUSTOM_CATEGORY;
  useEffect(() => {
    if (isCustom) setQuartileView("table");
  }, [isCustom]);

  // Switching asset class can disable the tab you are on (SIF has no Risk
  // today). Fall back to the first tab that still works rather than leaving
  // the user on a dead one showing a permanent error.
  useEffect(() => {
    const cap = caps.tabs[tab];
    if (cap && !cap.enabled) {
      const firstOk = TABS.find((t) => caps.tabs[t.key]?.enabled !== false);
      if (firstOk) setTab(firstOk.key);
    }
  }, [caps, tab]);

  // Benchmarks are an MF-only concept (no index tools on SIF), so drop any
  // selection on the way over instead of sending tickers that cannot resolve.
  useEffect(() => {
    if (!caps.benchmarks) setBenchmarks([]);
  }, [caps.benchmarks]);

  // CUSTOM_CATEGORY only means anything on the Quartile tab. Leaving it set
  // while switching to Returns/Risk/Scorecard would blank their Category
  // select (no <option> matches the sentinel) and fetch a category the
  // backend has never heard of, so fall back to a real one on the way out.
  // Guards the Returns/Risk fetch against out-of-order responses.
  const loadTicket = useRef(0);
  const lastRealCategory = useRef("LARGE CAP");
  useEffect(() => {
    if (!isCustom && category) lastRealCategory.current = category;
  }, [isCustom, category]);
  useEffect(() => {
    if (tab !== "quartile" && category === CUSTOM_CATEGORY) {
      setCategory(lastRealCategory.current);
    }
  }, [tab, category]);

  // Scorecard — the weighted multi-factor model from the Dashboard
  // workbook. `scoreWeights` is null until the first response tells us the
  // category's defaults; after that it's user-owned (the sliders), and
  // changing it re-requests scoring only — the backend caches the
  // underlying per-category metrics, so a slider drag never re-fetches
  // from MCP.
  const [scorecard, setScorecard] = useState<ScorecardResponse | null>(null);
  const [scoreLoading, setScoreLoading] = useState(false);
  const [scoreError, setScoreError] = useState<string | null>(null);
  const [scoreWindow, setScoreWindow] = useState("3Y");
  const [scoreWeightsByCategory, setScoreWeightsByCategory] = useState<
    Record<string, Record<string, number> | null>
  >({});
  const [showWeights, setShowWeights] = useState(false);
  const [expandedFund, setExpandedFund] = useState<string | null>(null);

  const [rows, setRows] = useState<(ReturnsRow | RiskRow)[]>([]);
  const [meta, setMeta] = useState<Record<string, unknown>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [asOf, setAsOf] = useState<string | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [indices, setIndices] = useState<IndexInfo[]>([]);
  const [benchmarks, setBenchmarks] = useState<string[]>([]);
  const [benchRows, setBenchRows] = useState<
    (BenchmarkReturnsRow | BenchmarkRiskRow)[]
  >([]);

  const toggle = (code: string) =>
    setSelected((prev) =>
      prev.includes(code) ? prev.filter((c) => c !== code) : [...prev, code]
    );

  // Which asset classes this deployment can serve. Fetched once: a
  // deployment without SIF credentials gets one option and no toggle.
  useEffect(() => {
    (async () => {
      try {
        const res = await fetch(`${BACKEND_URL}/screener/asset-classes`);
        const data = await res.json();
        if (Array.isArray(data.asset_classes)) setAssetClasses(data.asset_classes);
      } catch {
        /* toggle just stays hidden */
      }
    })();
  }, []);

  // Capabilities per asset class. Re-probed on switch so a server that has
  // gained tools since the page loaded is picked up.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await fetch(
          `${BACKEND_URL}/screener/capabilities?asset_class=${assetClass}`
        );
        const data: Capabilities = await res.json();
        if (!cancelled && data.tabs) setCaps(data);
      } catch {
        /* keep the last known capabilities rather than blanking the UI */
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [assetClass]);

  useEffect(() => {
    (async () => {
      try {
        const res = await fetch(
          `${BACKEND_URL}/screener/categories?asset_class=${assetClass}`
        );
        const data = await res.json();
        if (Array.isArray(data.categories) && data.categories.length) {
          setCategories(data.categories);
          // The previous asset class's category is meaningless here, so
          // always land on a valid one for the new universe.
          if (!data.categories.includes(category)) setCategory(data.categories[0]);
        }
      } catch {
        setError("Can't reach the analysis backend. Is Test_backend running?");
      } finally {
        // Whatever happened, stop holding the data fetches back.
        setSwitchingAsset(false);
      }
    })();
    // category is deliberately not a dep: this refetches the LIST when the
    // asset class changes, and including it would re-run on every pick.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [assetClass]);

  useEffect(() => {
    (async () => {
      try {
        const res = await fetch(`${BACKEND_URL}/screener/indices`);
        const data = await res.json();
        if (Array.isArray(data.indices)) setIndices(data.indices);
      } catch {
        /* picker stays empty — the table still works without benchmarks */
      }
    })();
  }, []);

  useEffect(() => {
    (async () => {
      try {
        const res = await fetch(`${BACKEND_URL}/screener/data-status`);
        const d = await res.json();
        if (d.latest_nav_date) setAsOf(d.latest_nav_date);
      } catch {
        /* footnote only — never blocks the table */
      }
    })();
  }, []);

  // Fetches (or re-fetches, on a cadence/periods change) the open fund's
  // quartile journey. Cache key includes both so switching those controls
  // doesn't show a stale series under the new labels.
  useEffect(() => {
    if (!journeyFund) return;
    const cacheKey = `${journeyFund.code}:${journeyCadence}:${journeyPeriods}`;
    if (journeys[cacheKey]) return;

    let cancelled = false;
    setJourneyLoading(true);
    setJourneyError(null);
    (async () => {
      try {
        const res = await fetch(
          `${BACKEND_URL}/screener/quartile-journey?scheme_code=${encodeURIComponent(
            journeyFund.code
          )}&cadence=${journeyCadence}&periods=${journeyPeriods}`
        );
        const data: QuartileJourney = await res.json();
        if (cancelled) return;
        if (data.error) {
          setJourneyError(String(data.error));
        } else {
          setJourneys((prev) => ({ ...prev, [cacheKey]: data }));
        }
      } catch {
        if (!cancelled) setJourneyError("Couldn't load the trend. The backend may be busy.");
      } finally {
        if (!cancelled) setJourneyLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [journeyFund, journeyCadence, journeyPeriods, journeys]);

  // Fetches the Quartile tab's data (table + insight panels, both from the
  // one response) whenever it's showing a category/cadence combination that
  // hasn't been fetched yet this session. Not on quartileView — Table and
  // Insights read the same data, so switching between them must never
  // refetch.
  useEffect(() => {
    if (tab !== "quartile") return;
    // Custom mode has its own fetch below; CUSTOM_CATEGORY is not a real
    // category and would come back empty.
    if (category === CUSTOM_CATEGORY) return;
    let cancelled = false;
    setInsightsLoading(true);
    setInsightsError(null);
    (async () => {
      try {
        const res = await fetch(
          `${BACKEND_URL}/screener/quartile-insights?category=${encodeURIComponent(
            category
          )}&cadence=${quartileCadence}&periods=${quartilePeriods}`
        );
        const data: QuartileInsights = await res.json();
        if (cancelled) return;
        if (data.error) setInsightsError(String(data.error));
        setInsights(data);
      } catch {
        if (!cancelled)
          setInsightsError("Couldn't load the category insights. The backend may be busy.");
      } finally {
        if (!cancelled) setInsightsLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [tab, category, quartileCadence, quartilePeriods]);

  // The basket's own fetch. Keyed on the scheme codes rather than the array
  // identity, so re-rendering with an equal basket does not refetch; adding
  // or removing a fund does.
  const basketKey = basket.map((f) => f.scheme_code).join(",");

  /**
   * Per-fund cache for the custom basket, so adding a fund fetches ONLY
   * that fund.
   *
   * The endpoint takes a list and returns one aligned block: every fund's
   * `history` is indexed against the period_labels of THAT request. So the
   * rows cannot simply be concatenated — a fund fetched alone can come back
   * with a different (or empty) label set than the same fund fetched
   * alongside an older one. What IS stable is the pairing of a period label
   * with a value, so the cache stores each fund keyed by label and the rows
   * are re-indexed against the merged union on every render.
   *
   * Keyed by cadence+periods too: changing either invalidates every row,
   * and a stale 13-period history must not be reused for a 6-period view.
   */
  const basketCache = useRef<Map<string, BasketCacheEntry>>(new Map());
  const basketCacheKey = `${quartileCadence}|${quartilePeriods}`;
  const lastCacheKey = useRef(basketCacheKey);
  if (lastCacheKey.current !== basketCacheKey) {
    basketCache.current = new Map();
    lastCacheKey.current = basketCacheKey;
  }

  // Which basket members still have no cached data — the only ones a new
  // request needs to ask for.
  const missingCodes = basket
    .map((f) => f.scheme_code)
    .filter((c) => !basketCache.current.has(c));

  useEffect(() => {
    if (tab !== "quartile" || !isCustom) return;
    if (!basketKey) {
      setCustom(null);
      setCustomError(null);
      return;
    }
    // Everything already cached: rebuild from the cache, no round trip.
    const needed = basket
      .map((f) => f.scheme_code)
      .filter((c) => !basketCache.current.has(c));
    if (needed.length === 0) {
      setCustom(buildFromCache(basket, basketCache.current, quartileCadence, quartilePeriods));
      setCustomLoading(false);
      return;
    }

    let cancelled = false;
    (async () => {
      // Only a full-table loader when nothing is cached yet; adding to an
      // existing basket keeps the rows up and pulses the new chip instead.
      if (basketCache.current.size === 0) setCustomLoading(true);
      setCustomError(null);
      try {
        // ONLY the funds we do not already have.
        const res = await fetch(
          `${BACKEND_URL}/screener/custom-quartiles?scheme_codes=${encodeURIComponent(
            needed.join(",")
          )}&cadence=${quartileCadence}&periods=${quartilePeriods}`
        );
        const data: CustomQuartiles = await res.json();
        if (cancelled) return;
        if (data.error) setCustomError(data.error);

        // Store each returned fund as label -> value pairs, which survive
        // being merged with rows fetched in a different request.
        for (const f of data.all_funds ?? []) {
          const byPeriod = new Map<string, { q: Quartile; r: number | null }>();
          (data.period_labels ?? []).forEach((label, i) => {
            byPeriod.set(label, {
              q: f.history?.[i] ?? null,
              r: f.returns?.[i] ?? null,
            });
          });
          basketCache.current.set(String(f.scheme_code), { fund: f, byPeriod });
        }
        // A code the server never mentioned (unknown scheme) is cached as an
        // empty row so it is not re-requested on every subsequent add.
        for (const code of needed) {
          if (!basketCache.current.has(code)) {
            basketCache.current.set(code, {
              fund: {
                scheme_code: code,
                scheme_name: code,
                fund_house: null,
                category: null,
                history: [],
                returns: [],
                rank: null,
                quartile: null,
                return_pct: null,
                error: "Not returned by the server",
              },
              byPeriod: new Map(),
            });
          }
        }
        setCustom(buildFromCache(basket, basketCache.current, quartileCadence, quartilePeriods));
      } catch (e) {
        if (!cancelled) setCustomError(String(e));
      } finally {
        if (!cancelled) setCustomLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
    // basket is covered by basketKey; including the array itself would
    // re-run on every render since it is rebuilt each time.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, isCustom, basketKey, quartileCadence, quartilePeriods]);

  // Funds in the basket that are not yet on screen — drives the chip pulse.
  const isAppendOnly = missingCodes.length > 0 && basketCache.current.size > 0;

  // The workbook's weights are per-category (Large Cap runs 0.5/0.3/0.2
  // without Sortino, Mid Cap 0.4/0.4/0.2 with it), so a category change
  // must drop the user's edits back to that category's defaults rather
  // than carrying one category's model onto another.
  //
  // The weights are keyed BY CATEGORY rather than reset in their own
  // effect. Resetting separately raced the fetch: both effects fired on a
  // category change, the fetch captured the previous category's weights in
  // its closure, and the two in-flight responses could land out of order —
  // so picking a new category could leave the previous category's table on
  // screen. Deriving the active weights here means one render, one request.
  const scoreWeights = scoreWeightsByCategory[category] ?? null;
  const setScoreWeights = useCallback(
    (w: Record<string, number> | null) =>
      setScoreWeightsByCategory((prev) => ({ ...prev, [category]: w })),
    [category]
  );

  useEffect(() => {
    setExpandedFund(null);
  }, [category]);

  // Scorecard fetch. Runs on category/window (new data) AND on weight
  // changes (re-score only) — the backend caches the per-category metric
  // payload for 45 min, so re-scoring is pure maths and returns instantly.
  useEffect(() => {
    if (tab !== "scorecard") return;
    let cancelled = false;
    setScoreLoading(true);
    setScoreError(null);
    // Drop the previous category's rows while the new ones load. A cold
    // category takes ~10s, and leaving the old table up under the new
    // category name is exactly the "dropdown isn't working" symptom.
    setScorecard((prev) => (prev && prev.category !== category ? null : prev));
    (async () => {
      try {
        const w = scoreWeights
          ? `&weights=${encodeURIComponent(JSON.stringify(scoreWeights))}`
          : "";
        const res = await fetch(
          `${BACKEND_URL}/screener/scorecard?category=${encodeURIComponent(
            category
          )}&window=${scoreWindow}${w}`
        );
        const data: ScorecardResponse = await res.json();
        if (cancelled) return;
        // A cold category takes ~10s while a cached one returns in
        // milliseconds, so responses CAN arrive out of order. The effect's
        // own `cancelled` flag does not cover that — it only guards this
        // run's cleanup. Checking the payload's own category against the
        // one now selected drops a stale response outright, which is what
        // otherwise left the previous category's funds under the new name.
        if (data.category && data.category !== category) return;
        if (data.error) setScoreError(String(data.error));
        setScorecard(data);
        // Adopt the server's defaults the first time we see a category so
        // the inputs have something to show; after that the user's edits
        // for that category are authoritative.
        if (!scoreWeights && data.weights) setScoreWeights(data.weights);
      } catch {
        if (!cancelled) setScoreError("Couldn't load the scorecard. The backend may be busy.");
      } finally {
        if (!cancelled) setScoreLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [tab, category, scoreWindow, scoreWeights, setScoreWeights]);

  // Returns and Risk keep their own fast single-period fetch. Quartile no
  // longer uses this path at all — its table and insight panels are both
  // driven by the one multi-period /screener/quartile-insights fetch below,
  // so the numbers in the table and the panels can never disagree.
  const load = useCallback(async () => {
    if (tab === "quartile" || tab === "scorecard") return;
    // Mid-switch `category` still names the previous universe, so a request
    // built from it can only fail. Show the loader and wait for the new
    // category list rather than firing a doomed request.
    if (switchingAsset) return;
    setLoading(true);
    setError(null);
    const bench = benchmarks.length
      ? `&benchmarks=${encodeURIComponent(benchmarks.join(","))}`
      : "";
    const url =
      tab === "returns"
        ? `${BACKEND_URL}/screener/returns?category=${encodeURIComponent(category)}&period=${period}${bench}&asset_class=${assetClass}`
        : `${BACKEND_URL}/screener/risk?category=${encodeURIComponent(category)}&window=${window}${bench}`;
    // Every run gets a ticket; only the newest one may write state. Without
    // this, switching asset class raced: `category` still held the previous
    // universe's value for a tick, that request errored, and its setError
    // landed AFTER the corrected request had already succeeded — leaving a
    // stale "No funds found" banner sitting above a full table.
    const ticket = ++loadTicket.current;
    try {
      const res = await fetch(url);
      const data = await res.json();
      if (ticket !== loadTicket.current) return;
      setError(data.error ? String(data.error) : null);
      setRows(Array.isArray(data.results) ? data.results : []);
      setBenchRows(Array.isArray(data.benchmarks) ? data.benchmarks : []);
      setMeta(data);
    } catch {
      if (ticket !== loadTicket.current) return;
      setError("Request failed. The backend may still be starting up.");
      setRows([]);
    } finally {
      if (ticket === loadTicket.current) setLoading(false);
    }
  }, [tab, category, period, window, benchmarks, assetClass, switchingAsset]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    // Codes from a previous category/tab would be meaningless in the new
    // set. Changing benchmarks leaves the fund rows alone, so the selection
    // survives that.
    setSelected([]);
  }, [tab, category, period, window]);

  const ranked = useMemo(() => {
    const valid = rows.filter((r) => !("error" in r && r.error));
    if (tab === "returns") {
      return [...valid].sort(
        (a, b) =>
          ((b as ReturnsRow).return_pct ?? -Infinity) -
          ((a as ReturnsRow).return_pct ?? -Infinity)
      );
    }
    return [...valid].sort(
      (a, b) =>
        ((b as RiskRow).sharpe_ratio ?? -Infinity) -
        ((a as RiskRow).sharpe_ratio ?? -Infinity)
    );
  }, [rows, tab]);

  // Quartile tab's table rows: server already sorts all_funds by current
  // rank (1 = best, unranked funds last) — see category_quartile_insights.
  // One source for the table whichever mode is on, so the rendering path
  // below stays single. Custom rows carry an extra `category`, which is the
  // only thing the table treats differently.
  const quartileFunds: (QuartileFundRow & { category?: string | null })[] =
    isCustom ? custom?.all_funds ?? [] : insights?.all_funds ?? [];
  const quartileLabels = isCustom
    ? custom?.period_labels ?? []
    : insights?.period_labels ?? [];

  // The dropdown beside the Quartile badges: every category that has no badge
  // of its own. Derived from the live list rather than a second hardcoded
  // array, so a category the backend adds later shows up without a code
  // change — and none is ever listed twice or dropped entirely.
  const otherCategories = useMemo(
    () =>
      categories.filter(
        (c) => !QUARTILE_MAIN_CATEGORIES.some((m) => m.value === c)
      ),
    [categories]
  );
  const isOtherCategory = !QUARTILE_MAIN_CATEGORIES.some(
    (m) => m.value === category
  );

  /**
   * The quartile grid as a workbook — same export the reference
   * mf-research-qr dashboard offers on its Quartile Ranking tab.
   *
   * Two cells per period, the quartile AND the return that produced it,
   * because a grid of bare 1s and 4s is unusable away from the colour
   * coding on screen. Columns run latest first, matching the table.
   *
   * Built lazily on click (see DownloadButton), not memoised: it is a few
   * hundred rows of string work that most visits never ask for.
   */
  const buildQuartileExport = (): SheetSpec | null => {
    if (quartileFunds.length === 0) return null;
    if (!isCustom && !insights) return null;
    const labels = quartileLabels;
    const order = labels.map((_l, i) => i).reverse();

    const cols: SheetSpec["columns"] = [
      { key: "rank", label: "#", type: "int", width: 6 },
      { key: "fund", label: "Fund Name", type: "text", width: 46 },
      { key: "house", label: "Fund House", type: "text", width: 26 },
      // Only in custom mode, where rows span categories and a bare Q would
      // not say which peer group ranked it.
      ...(isCustom
        ? [{ key: "cat", label: "Category", type: "text" as const, width: 22 }]
        : []),
    ];
    for (const i of order) {
      const head = periodRangeLabel(labels[i]);
      cols.push({ key: `q${i}`, label: `${head} - Quartile`, type: "int", width: 12 });
      cols.push({ key: `r${i}`, label: `${head} - Return`, type: "percent", width: 14 });
    }

    const rows: SheetSpec["rows"] = quartileFunds.map((f) => {
      const row: SheetSpec["rows"][number] = {
        rank: f.rank ?? null,
        fund: fundLabel(f.scheme_name, f.scheme_code),
        house: f.fund_house ?? "",
        ...(isCustom ? { cat: f.category ?? "" } : {}),
      };
      for (const i of order) {
        row[`q${i}`] = f.history[i] ?? null;
        // The backend hands back percent-scaled numbers (12.34 = 12.34%),
        // but Excel's percent format multiplies by 100 on display — so the
        // cell has to carry the fraction, or every return reads 100x high.
        const ret = f.returns[i];
        row[`r${i}`] = ret === null || ret === undefined ? null : ret / 100;
      }
      return row;
    });

    const mode = QUARTILE_MODES[quartileMode].label;
    const scope = isCustom ? "Custom basket" : category;
    const span =
      labels.length > 0 ? `${labels[0]} to ${labels[labels.length - 1]}` : "—";
    return {
      sheet: `Quartiles ${mode}`,
      title: `Quartile Ranking - ${scope} (${mode})`,
      meta: [
        ["Category", scope],
        ["Mode", mode],
        ["Periods", `${labels.length} (${span})`],
        ["Funds", String(quartileFunds.length)],
        [
          "Ranked within",
          isCustom
            ? "Each fund's OWN category — these funds span categories, so a Q1 "
              + "in one row is not the same peer group as a Q1 in another. The "
              + "Category column says which."
            : "The whole category",
        ],
        [
          "Quartile",
          "Q1 is the best-performing quarter of the peer group, Q4 the worst. "
          + "An empty cell means the fund was not ranked that period, usually "
          + "because it had not launched or had no return to rank.",
        ],
        ["Rank", "The fund's rank in the LATEST period, which is how the rows are ordered"],
        ["Column order", "Latest to oldest, left to right"],
        ["Generated", new Date().toLocaleString()],
      ],
      columns: cols,
      rows,
      fileName: `Quartiles - ${scope} - ${mode} - ${labels[labels.length - 1] ?? "latest"}`,
    };
  };

  return (
    <div className="screener">
      <header className="screener-head">
        <Link href="/" className="screener-back">
          <span className="chev chev-left" aria-hidden="true" />
          Back
        </Link>
        <div>
          <h1 className="screener-title">Fund Screener</h1>
          <p className="screener-sub">
            Ranked category data, straight from the live NAV snapshot.
          </p>
        </div>
        <div className="screener-head-tools">
          <ThemeToggle />
        </div>
      </header>

      {/* Asset class picks the UNIVERSE; the tabs below are then filtered
          to what that universe's server can actually answer. Hidden when
          only one asset class is configured — a toggle with one option is
          just noise. */}
      {assetClasses.length > 1 && (
        <div className="asset-class-bar">
          <span className="asset-class-label">Asset class</span>
          <div className="screener-view-toggle" role="tablist" aria-label="Asset class">
            {assetClasses.map((a) => (
              <button
                key={a.value}
                role="tab"
                aria-selected={assetClass === a.value}
                className={`view-toggle-btn ${assetClass === a.value ? "is-active" : ""}`}
                onClick={() => {
                  if (a.value === assetClass) return;
                  // Clear the outgoing universe's rows and any error with
                  // them, so nothing from the old asset class is on screen
                  // while the new one loads.
                  setSwitchingAsset(true);
                  setError(null);
                  setRows([]);
                  setBenchRows([]);
                  setAssetClass(a.value);
                }}
              >
                {a.label}
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="screener-controls">
        <div className="screener-tabs" role="tablist">
          {TABS.map(({ key, label }) => {
            const cap = caps.tabs[key];
            // Absent from the probe means "no opinion" — treat as enabled
            // rather than hiding a tab because a capability call failed.
            const enabled = cap ? cap.enabled : true;
            return (
              <button
                key={key}
                role="tab"
                aria-selected={tab === key}
                disabled={!enabled}
                className={`screener-tab ${tab === key ? "is-active" : ""}${
                  enabled ? "" : " is-unavailable"
                }`}
                onClick={() => enabled && setTab(key)}
                title={
                  enabled
                    ? undefined
                    : `Not available for this asset class yet — the server does not expose ${
                        cap?.missing.join(", ") || "the required data"
                      }.`
                }
              >
                {label}
              </button>
            );
          })}
        </div>

        <div className="screener-selects">
          {/* On Quartile the category control is not here — it moves down
              into the row the stat cards used to occupy, where the badges
              have the full width of the page to lay out in. */}
          {tab !== "quartile" && (
            <label className="screener-field">
              <span>Category</span>
              <select
                id="screener-category"
                value={category}
                onChange={(e) => setCategory(e.target.value)}
              >
                {categories.length === 0 && <option>{category}</option>}
                {categories.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </label>
          )}

          {tab === "risk" ? (
            <label className="screener-field">
              <span>Window</span>
              <select
                id="screener-window"
                value={window}
                onChange={(e) => setWindow(e.target.value)}
              >
                {RISK_WINDOWS.map((w) => (
                  <option key={w} value={w}>
                    {w}
                  </option>
                ))}
              </select>
            </label>
          ) : tab === "returns" ? (
            <label className="screener-field">
              <span>Period</span>
              <select
                id="screener-period"
                value={period}
                onChange={(e) => setPeriod(e.target.value)}
              >
                {PERIODS.map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </select>
            </label>
          ) : tab === "scorecard" ? (
            <label className="screener-field">
              <span>Window</span>
              <select
                id="screener-score-window"
                value={scoreWindow}
                onChange={(e) => setScoreWindow(e.target.value)}
              >
                {SCORECARD_WINDOWS.map((w) => (
                  <option key={w} value={w}>
                    {w}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <div className="screener-field">
              <span>Period</span>
              <div className="screener-view-toggle" role="tablist" aria-label="Quartile period">
                {(Object.keys(QUARTILE_MODES) as (keyof typeof QUARTILE_MODES)[]).map((m) => (
                  <button
                    key={m}
                    role="tab"
                    aria-selected={quartileMode === m}
                    className={`view-toggle-btn ${quartileMode === m ? "is-active" : ""}`}
                    onClick={() => setQuartileMode(m)}
                  >
                    {QUARTILE_MODES[m].label}
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* Quartile ranks funds only against each other for one period —
              a benchmark index has no quartile of its own, so the picker
              (and its returns/risk-only meaning) doesn't apply here. */}
          {tab !== "quartile" && tab !== "scorecard" && caps.benchmarks && (
            <BenchmarkPicker
              indices={indices}
              selected={benchmarks}
              onChange={setBenchmarks}
            />
          )}
        </div>
      </div>

      {/* Suppressed mid-switch: the outgoing universe's error is not about
          the incoming one, and the skeleton already says "loading". */}
      {error && !switchingAsset && <p className="screener-error">{error}</p>}

      {/* Quartile trades the Funds/Ranked/Periods cards for the category
          badges in the same strip: the counts were a restatement of what the
          table already shows, and sweeping categories is the job here. */}
      {tab === "quartile" && (
        <div className="screener-category-row">
          <span className="screener-category-label">Category</span>
          <div className="category-badges">
            {QUARTILE_MAIN_CATEGORIES.map((c) => (
              <button
                key={c.value}
                type="button"
                aria-pressed={category === c.value}
                className={`category-badge ${category === c.value ? "is-active" : ""}`}
                onClick={() => setCategory(c.value)}
                title={c.value}
              >
                {c.label}
              </button>
            ))}
            {/* Anything outside the seven. Its value is "" while a badge owns
                the selection, so the placeholder shows; once an other category
                is picked the select displays it and takes the accent border,
                since no badge can show it is active. */}
            <select
              id="screener-category"
              aria-label="Other categories"
              className={`category-other ${isOtherCategory ? "is-active" : ""}`}
              value={isOtherCategory ? category : ""}
              onChange={(e) => {
                if (e.target.value) setCategory(e.target.value);
              }}
            >
              <option value="">Other categories…</option>
              {otherCategories.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
            {/* Last in the row, after the real categories: it is a different
                kind of thing — a basket you assemble, not a category the
                backend knows about. */}
            <button
              type="button"
              aria-pressed={isCustom}
              className={`category-badge is-custom ${isCustom ? "is-active" : ""}`}
              onClick={() => setCategory(CUSTOM_CATEGORY)}
              title="Pick specific funds, from any category"
            >
              + Custom
              {basket.length > 0 && (
                <span className="category-badge-count">{basket.length}</span>
              )}
            </button>
          </div>
        </div>
      )}

      {tab === "quartile" && isCustom && (
        <FundBasketPicker
          basket={basket}
          pending={basket
            .filter((f) => !(custom?.all_funds ?? []).some(
              (r) => r.scheme_code === f.scheme_code))
            .map((f) => f.scheme_code)}
          loading={customLoading || isAppendOnly}
          assetClass={assetClass}
          onAdd={(f) =>
            setBasket((b) =>
              b.length >= CUSTOM_BASKET_MAX ||
              b.some((x) => x.scheme_code === f.scheme_code)
                ? b
                : [...b, f]
            )
          }
          onRemove={(code) =>
            setBasket((b) => b.filter((f) => f.scheme_code !== code))
          }
          onClear={() => setBasket([])}
        />
      )}

      <div className="screener-summary">
        {tab === "returns" && meta.computed !== undefined && (
          <>
            <Stat label="Funds" value={String(meta.total_funds ?? "—")} />
            <Stat label="Computed" value={String(meta.computed ?? "—")} />
            <Stat
              label="Category average"
              value={`${NUM(meta.avg_return_pct as number)}%`}
              tone={(meta.avg_return_pct as number) >= 0 ? "good" : "bad"}
            />
          </>
        )}
        {tab === "risk" && meta.count !== undefined && (
          <>
            <Stat label="Funds" value={String(meta.count ?? "—")} />
            <Stat label="Months used" value={String(meta.n_months ?? "—")} />
            <Stat
              label="Risk-free rate"
              value={`${NUM(meta.risk_free_rate_pct as number)}%`}
            />
          </>
        )}
        {tab === "scorecard" && scorecard && !scorecard.error && (
          <>
            <Stat label="Funds scored" value={String(scorecard.count)} />
            <Stat label="Benchmark" value={scorecard.benchmark_name ?? "—"} />
            <Stat
              label="Risk-free rate"
              value={`${NUM(scorecard.risk_free_rate_pct as number)}%`}
            />
          </>
        )}
      </div>

      {/* Nothing to legend or download until the basket has funds in it. */}
      {tab === "quartile" && !(isCustom && basket.length === 0) && (
        <div className="screener-quartile-bar">
          {/* The Q1–Q4 legend describes the pill colors in the Table;
              Insights has its own vocabulary (Fallen Angels, Strike Rate…)
              so the legend would just be noise there. */}
          {quartileView !== "insights" ? (
            <div className="screener-quartile-legend">
              <span className="item"><span className={quartilePillClass(1)}>Q1</span> <strong>Top 25%</strong></span>
              <span className="item"><span className={quartilePillClass(2)}>Q2</span> <strong>25–50%</strong></span>
              <span className="item"><span className={quartilePillClass(3)}>Q3</span> <strong>50–75%</strong></span>
              <span className="item"><span className={quartilePillClass(4)}>Q4</span> <strong>Bottom 25%</strong></span>
            </div>
          ) : (
            <div />
          )}
          <div className="screener-quartile-actions">
          {/* Insights are category-wide cohort analytics (Most Consistent,
              Fallen Angels…) computed over a whole peer group. A basket of
              up to 15 hand-picked funds is not one, so the toggle is hidden
              rather than offered and left to produce nonsense. */}
          {!isCustom && (
          <div className="screener-view-toggle" role="tablist" aria-label="Quartile view">
            <button
              role="tab"
              aria-selected={quartileView === "table"}
              className={`view-toggle-btn ${quartileView === "table" ? "is-active" : ""}`}
              onClick={() => setQuartileView("table")}
            >
              Table
            </button>
            <button
              role="tab"
              aria-selected={quartileView === "insights"}
              className={`view-toggle-btn ${quartileView === "insights" ? "is-active" : ""}`}
              onClick={() => setQuartileView("insights")}
            >
              Insights
            </button>
          </div>
          )}
          {/* Exports the table's rows whichever view is showing — the
              Insights panels are derived from the same all_funds grid, so
              the workbook is the right export for both. */}
          <DownloadButton
            build={buildQuartileExport}
            disabledHint="No ranked funds in this category yet"
          />
          </div>
        </div>
      )}

      {tab === "scorecard" ? (
        <ScorecardView
          data={scorecard}
          loading={scoreLoading}
          error={scoreError}
          weights={scoreWeights}
          onWeightsChange={setScoreWeights}
          showWeights={showWeights}
          onToggleWeights={() => setShowWeights((v) => !v)}
          expandedFund={expandedFund}
          onExpandFund={(code) => setExpandedFund((c) => (c === code ? null : code))}
        />
      ) : tab === "quartile" && quartileView === "insights" && !isCustom ? (
        <QuartileInsightPanels
          insights={insights}
          loading={insightsLoading}
          error={insightsError}
          onFundClick={(code, name) => setJourneyFund({ code, name })}
        />
      ) : (
      <div className="screener-table-wrap">
        {tab === "quartile" ? (
          isCustom && basket.length === 0 ? (
            <p className="screener-empty">
              Search above to add funds. They can come from any category — each
              fund keeps the quartile it holds within its own category.
            </p>
          ) : customLoading || (insightsLoading && !isCustom) ? (
            <p className="screener-empty">
              {isCustom
                ? `Fetching ${basket.length} fund${basket.length === 1 ? "" : "s"}…`
                : `Building ${category} history — one call per fund, can take under a minute the first time for a new category…`}
            </p>
          ) : (isCustom ? customError : insightsError) ? (
            <p className="screener-error">{isCustom ? customError : insightsError}</p>
          ) : quartileFunds.length === 0 ? (
            <p className="screener-empty">No funds returned for this selection.</p>
          ) : (
            <QuartileHistoryTable
              funds={quartileFunds}
              periodLabels={quartileLabels}
              showCategory={isCustom}
              selected={selected}
              onToggle={toggle}
              onFundClick={(code, name) => setJourneyFund({ code, name })}
            />
          )
        ) : loading || switchingAsset ? (
          <TableSkeleton rows={8} cols={tab === "returns" ? 5 : 7} />
        ) : ranked.length === 0 ? (
          <p className="screener-empty">No funds returned for this selection.</p>
        ) : tab === "returns" ? (
          <table className="screener-table">
            <thead>
              <tr>
                <th className="col-pick" />
                <th className="col-rank">#</th>
                <th>Fund</th>
                <th>House</th>
                <th className="num">Return</th>
                <th className="num">CAGR</th>
              </tr>
            </thead>
            <tbody>
              {/* Benchmarks sit above the ranking, not inside it — they are
                  the line to measure against, not a competitor. */}
              {(benchRows as BenchmarkReturnsRow[]).map((b) => (
                <tr key={b.ticker} className="is-benchmark">
                  <td className="col-pick" />
                  <td className="col-rank">—</td>
                  <td className="col-name">
                    {b.index_name}
                    <span className="bench-tag">Benchmark</span>
                  </td>
                  <td className="col-house">Index</td>
                  <td className={`num ${(b.return_pct ?? 0) >= 0 ? "pos" : "neg"}`}>
                    {NUM(b.return_pct)}%
                  </td>
                  <td className="num">{NUM(b.cagr_pct)}</td>
                </tr>
              ))}
              {(ranked as ReturnsRow[]).map((r, i) => (
                <tr
                  key={r.scheme_code}
                  className={selected.includes(String(r.scheme_code)) ? "is-picked" : ""}
                >
                  <td className="col-pick">
                    <input
                      type="checkbox"
                      id={`pick-${r.scheme_code}`}
                      checked={selected.includes(String(r.scheme_code))}
                      onChange={() => toggle(String(r.scheme_code))}
                      aria-label={`Select ${fundLabel(r.scheme_name, r.scheme_code)}`}
                    />
                  </td>
                  <td className="col-rank">{i + 1}</td>
                  <td className="col-name"><FundName name={r.scheme_name} code={r.scheme_code} /></td>
                  <td className="col-house">{r.fund_house ?? "—"}</td>
                  <td
                    className={`num ${(r.return_pct ?? 0) >= 0 ? "pos" : "neg"}`}
                  >
                    {NUM(r.return_pct)}%
                  </td>
                  <td className="num">{NUM(r.cagr_pct)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <table className="screener-table">
            <thead>
              <tr>
                <th className="col-pick" />
                <th className="col-rank">#</th>
                <th>Fund</th>
                <th>House</th>
                <th className="num">Sharpe</th>
                <th className="num">Std dev</th>
                <th className="num">Beta</th>
                <th className="num">Max DD</th>
                <th className="num">Calmar</th>
              </tr>
            </thead>
            <tbody>
              {/* Beta, max drawdown and Calmar are fund-vs-benchmark
                  measures, so the benchmark itself has no value for them. */}
              {(benchRows as BenchmarkRiskRow[]).map((b) => (
                <tr key={b.ticker} className="is-benchmark">
                  <td className="col-pick" />
                  <td className="col-rank">—</td>
                  <td className="col-name">
                    {b.index_name}
                    <span className="bench-tag">Benchmark</span>
                  </td>
                  <td className="col-house">Index</td>
                  <td className={`num ${(b.sharpe_ratio ?? 0) >= 0 ? "pos" : "neg"}`}>
                    {NUM(b.sharpe_ratio)}
                  </td>
                  <td className="num">{NUM(b.std_dev_pct)}%</td>
                  <td className="num">—</td>
                  <td className="num">—</td>
                  <td className="num">—</td>
                </tr>
              ))}
              {(ranked as RiskRow[]).map((r, i) => (
                <tr
                  key={r.scheme_code}
                  className={selected.includes(String(r.scheme_code)) ? "is-picked" : ""}
                >
                  <td className="col-pick">
                    <input
                      type="checkbox"
                      id={`pick-risk-${r.scheme_code}`}
                      checked={selected.includes(String(r.scheme_code))}
                      onChange={() => toggle(String(r.scheme_code))}
                      aria-label={`Select ${fundLabel(r.scheme_name, r.scheme_code)}`}
                    />
                  </td>
                  <td className="col-rank">{i + 1}</td>
                  <td className="col-name"><FundName name={r.scheme_name} code={r.scheme_code} /></td>
                  <td className="col-house">{r.fund_house ?? "—"}</td>
                  <td
                    className={`num ${(r.sharpe_ratio ?? 0) >= 0 ? "pos" : "neg"}`}
                  >
                    {NUM(r.sharpe_ratio)}
                  </td>
                  <td className="num">{NUM(r.std_dev_pct)}%</td>
                  <td className="num">{NUM(r.beta)}</td>
                  <td className="num neg">{NUM(r.max_drawdown_pct)}%</td>
                  <td className="num">{NUM(r.calmar_ratio)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      )}

      {selected.length > 0 && (
        <div className="screener-selbar">
          <span>
            {selected.length} fund{selected.length > 1 ? "s" : ""} selected
            {tab === "quartile" ? "" : " as chat context"}
          </span>
          <button onClick={() => setSelected([])}>Clear</button>
        </div>
      )}

      {/* Quartile and Scorecard are display-only tabs: intentionally NOT
          wired into the Screener Agent's context yet. On those tabs the
          chat dock keeps showing the last returns/risk view it had (or an
          empty returns view on first load) instead of leaking their rows
          into useAgentContext, which only accepts "returns" | "risk". */}
      <ScreenerChat
        context={{
          tab: tab === "quartile" || tab === "scorecard" ? "returns" : tab,
          category,
          period,
          window,
          rows:
            tab === "quartile" || tab === "scorecard"
              ? []
              : (ranked as (ReturnsRow | RiskRow)[]),
          benchmarks: tab === "quartile" || tab === "scorecard" ? [] : benchRows,
          selected: tab === "quartile" || tab === "scorecard" ? [] : selected,
          asOf: asOf ?? (meta.as_of as string) ?? null,
        }}
      />

      <p className="screener-foot">
        {tab === "risk" && meta.benchmark_note
          ? String(meta.benchmark_note)
          : tab === "risk"
            ? `Risk computed over ${meta.window ?? window} to ${meta.as_of ?? "—"}, benchmarked against each category's default index.`
            : tab === "quartile"
              ? isCustom
                ? `Each fund ranked within its OWN category by calendar-${quartileCadence} returns over the last ${quartilePeriods} periods — a Q1 in one row is not the same peer group as a Q1 in another. Not yet available to the Screener Agent chat.`
                : `Ranked within ${category} by calendar-${quartileCadence} returns over the last ${quartilePeriods} periods. Not yet available to the Screener Agent chat.`
              : tab === "scorecard"
                ? `Weighted score over ${scoreWindow} to ${scorecard?.as_of ?? "—"}, ranked within ${category} against ${scorecard?.benchmark_name ?? "its benchmark"}. Not yet available to the Screener Agent chat.`
                : `NAV data as of ${asOf ?? meta.as_of ?? "—"}.`}
      </p>

      {journeyFund && (
        <JourneyModal
          fund={journeyFund}
          journey={journeys[`${journeyFund.code}:${journeyCadence}:${journeyPeriods}`] ?? null}
          loading={journeyLoading}
          error={journeyError}
          cadence={journeyCadence}
          periods={journeyPeriods}
          onCadenceChange={setJourneyCadence}
          onPeriodsChange={setJourneyPeriods}
          onClose={() => setJourneyFund(null)}
        />
      )}
    </div>
  );
}

/**
 * One editable weight, as a percentage box.
 *
 * The value is typed, not dragged, and commits on blur or Enter rather
 * than on every keystroke — because committing live would re-run the
 * auto-balance on each character, rewriting every OTHER box while the
 * caret is still mid-number. Local draft state keeps typing stable; the
 * committed value flows back down as `valuePct` once balancing settles.
 *
 * Escape abandons the edit, and ArrowUp/Down nudge by 1% for fine tuning
 * without reaching for the mouse.
 */
function WeightInputRow({
  label,
  hint,
  valuePct,
  off,
  onCommit,
  onToggle,
}: {
  label: string;
  hint: string;
  valuePct: number;
  off: boolean;
  onCommit: (pct: number) => void;
  onToggle: () => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const shown = draft ?? (off ? "0" : String(Math.round(valuePct)));

  const commit = (raw: string | null) => {
    setDraft(null);
    if (raw === null) return;
    const n = Number(raw);
    if (!Number.isFinite(n)) return;
    if (Math.round(n) === Math.round(valuePct)) return;
    onCommit(n);
  };

  return (
    <div className={`weight-row ${off ? "is-off" : ""}`}>
      <button
        type="button"
        className="weight-toggle"
        onClick={onToggle}
        title={off ? "Add to the model" : "Drop from the model"}
      >
        <span className="weight-label">{label}</span>
        <span className="weight-dir">{hint}</span>
      </button>
      <div className="weight-input-wrap">
        <input
          type="number"
          className="weight-input"
          min={0}
          max={100}
          step={1}
          value={shown}
          aria-label={`${label} weight, percent`}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={(e) => commit(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              commit((e.target as HTMLInputElement).value);
              (e.target as HTMLInputElement).blur();
            } else if (e.key === "Escape") {
              setDraft(null);
              (e.target as HTMLInputElement).blur();
            } else if (e.key === "ArrowUp" || e.key === "ArrowDown") {
              e.preventDefault();
              const base = Number(shown) || 0;
              commit(String(base + (e.key === "ArrowUp" ? 1 : -1)));
            }
          }}
        />
        <span className="weight-input-suffix">%</span>
      </div>
    </div>
  );
}

/** 0–100 composite → the same q-pill colour language as the Quartile tab. */
function scoreToneClass(score: number | null): string {
  if (score == null) return "score-pill score-pill-nil";
  if (score >= 75) return "score-pill score-pill-1";
  if (score >= 50) return "score-pill score-pill-2";
  if (score >= 25) return "score-pill score-pill-3";
  return "score-pill score-pill-4";
}

/**
 * The Scorecard tab: the "Dashboard (All Categories)" workbook's weighted
 * multi-factor model, rendered as a ranked table with editable weights.
 *
 * Scoring happens on the backend but over a CACHED per-category payload,
 * so moving a slider re-ranks without re-fetching from MCP. Two of the
 * workbook's parameters can't be derived from our data and are dropped —
 * `dropped_parameters` drives the notice that says so, rather than letting
 * the model silently differ from the sheet.
 */
function ScorecardView({
  data,
  loading,
  error,
  weights,
  onWeightsChange,
  showWeights,
  onToggleWeights,
  expandedFund,
  onExpandFund,
}: {
  data: ScorecardResponse | null;
  loading: boolean;
  error: string | null;
  weights: Record<string, number> | null;
  onWeightsChange: (w: Record<string, number>) => void;
  showWeights: boolean;
  onToggleWeights: () => void;
  expandedFund: string | null;
  onExpandFund: (code: string) => void;
}) {
  if (error) return <p className="screener-error">{error}</p>;
  if (!data && loading) {
    return (
      <div className="screener-table-wrap">
        <p className="screener-empty">Scoring funds…</p>
      </div>
    );
  }
  if (!data) return null;
  if (data.error && data.results.length === 0) {
    return <p className="screener-error">{data.error}</p>;
  }

  const params = data.parameters ?? [];
  const groups = data.groups ?? [];
  const active = weights ?? data.weights ?? {};

  const rawTotal = Object.values(active).reduce((s, v) => s + (v > 0 ? v : 0), 0);
  // Raw weights are just ratios — what actually drives the score is each
  // one's SHARE of the total. Showing that share as a % is the honest
  // number, and it removes the "my weights add to 1.17, is that broken?"
  // question the raw view invited.
  const pct = (v: number) => (rawTotal > 0 ? (v / rawTotal) * 100 : 0);

  /**
   * Set one parameter to an exact percentage and rebalance the rest so the
   * model still sums to 100%.
   *
   * The remaining budget (100 - target) is spread across the OTHER active
   * parameters in proportion to what they already hold, so their relative
   * balance is preserved — raising Alpha from 12% to 30% pushes everything
   * else down evenly rather than draining one neighbour.
   *
   * Weights are stored as fractions of 1 to match the backend contract, so
   * a percentage in becomes /100 on the way out.
   */
  const setWeightPct = (key: string, nextPct: number) => {
    const target = Math.max(0, Math.min(100, nextPct));
    const others = Object.entries(active).filter(([k, v]) => k !== key && v > 0);
    const othersTotal = others.reduce((s, [, v]) => s + v, 0);

    const next: Record<string, number> = { ...active, [key]: target / 100 };

    if (target >= 100) {
      // One parameter takes the whole model; everything else is off.
      for (const [k] of others) next[k] = 0;
      return onWeightsChange(next);
    }

    const remaining = (100 - target) / 100;
    if (othersTotal > 0) {
      for (const [k, v] of others) next[k] = (v / othersTotal) * remaining;
    } else {
      // Nothing else is on — give the remainder back to the defaults so the
      // model does not silently become single-factor.
      const fallback = Object.entries(data.weights ?? {}).filter(
        ([k, v]) => k !== key && v > 0
      );
      const fbTotal = fallback.reduce((s, [, v]) => s + v, 0);
      for (const [k, v] of fallback) {
        next[k] = fbTotal > 0 ? (v / fbTotal) * remaining : 0;
      }
    }
    onWeightsChange(next);
  };

  /** Toggle a parameter off (0) or back on at a sensible starting share. */
  const toggleParam = (key: string, currentlyOff: boolean) => {
    if (!currentlyOff) return setWeightPct(key, 0);
    const restore = data.weights?.[key] || 0.1;
    setWeightPct(key, pct(restore) || 10);
  };

  const resetWeights = () => onWeightsChange({ ...data.weights });
  const isModified =
    JSON.stringify(
      Object.fromEntries(Object.entries(active).filter(([, v]) => v > 0))
    ) !==
    JSON.stringify(
      Object.fromEntries(Object.entries(data.weights ?? {}).filter(([, v]) => v > 0))
    );

  const groupMeta = groups.map((g) => {
    const groupParams = params.filter((p) => p.group === g.key);
    const total = groupParams.reduce((s, p) => s + (active[p.key] ?? 0), 0);
    return { ...g, params: groupParams, total, share: pct(total) };
  });

  return (
    <>
      <div className="scorecard-bar">
        <div className="scorecard-note">
          Funds ranked on a weighted 0–100 score. Each parameter is percentile-ranked
          within {data.category}, so metrics in different units combine fairly.
        </div>
        <button
          className={`view-toggle-btn ${showWeights ? "is-active" : ""} scorecard-weights-btn`}
          onClick={onToggleWeights}
        >
          {showWeights ? "Hide weights" : "Adjust weights"}
          {isModified && <span className="weights-dot" title="Weights differ from defaults" />}
        </button>
      </div>

      {showWeights && (
        <div className="weights-panel">
          <div className="weights-head">
            <div>
              <div className="weights-title">
                Model weights
                {isModified && <span className="weights-badge">Customised</span>}
              </div>
              <div className="weights-sub">
                Type any parameter&apos;s share and the rest rebalance to keep the model
                at <strong>100%</strong>. Click a name to switch it off.
              </div>
            </div>
            <button
              className="weights-reset"
              onClick={resetWeights}
              disabled={!isModified}
            >
              Reset to {data.category} defaults
            </button>
          </div>

          {/* One bar showing how the whole model splits across the three
              groups — the thing the old three-column layout hid, since a
              0.06 group and a 0.71 group occupied equal screen space. */}
          <div className="weights-split">
            {groupMeta.map((g) => (
              <div
                key={g.key}
                className={`weights-split-seg seg-${g.key}`}
                style={{ width: `${g.share}%` }}
                title={`${g.label}: ${g.share.toFixed(0)}% of the model`}
              >
                {g.share >= 12 && (
                  <>
                    <span className="seg-pct">{g.share.toFixed(0)}%</span>
                    <span className="seg-label">{g.label.replace(" Ratios", "")}</span>
                  </>
                )}
              </div>
            ))}
          </div>

          <div className="weights-groups">
            {groupMeta.map((g) => (
              <div key={g.key} className="weights-group">
                <div className="weights-group-head">
                  <span className={`weights-group-title dot-${g.key}`}>{g.label}</span>
                  <span className="weights-group-total">{g.share.toFixed(0)}%</span>
                </div>
                {g.params.map((p) => {
                  const raw = active[p.key] ?? 0;
                  const off = raw <= 0;
                  return (
                    <WeightInputRow
                      key={p.key}
                      label={p.label}
                      hint={p.higher_better ? "higher is better" : "lower is better"}
                      valuePct={pct(raw)}
                      off={off}
                      onCommit={(v) => setWeightPct(p.key, v)}
                      onToggle={() => toggleParam(p.key, off)}
                    />
                  );
                })}
              </div>
            ))}
          </div>

          {data.dropped_parameters?.length > 0 && (
            <div className="weights-dropped">
              <strong>Not in this model:</strong>{" "}
              {data.dropped_parameters.map((d, i) => (
                <span key={d.label}>
                  {i > 0 && " · "}
                  <span title={d.reason}>
                    {d.label} ({d.sheet_weight.toFixed(2)} in the sheet)
                  </span>
                </span>
              ))}
              {" — "}neither is derivable from the fund data available here, so the
              remaining weights carry the whole model.
            </div>
          )}
        </div>
      )}

      <div className="screener-table-wrap">
        {data.results.length === 0 ? (
          <p className="screener-empty">No funds could be scored for this selection.</p>
        ) : (
          <table className="screener-table scorecard-table">
            <thead>
              <tr>
                <th className="col-rank">#</th>
                <th>Fund</th>
                <th className="num">Score</th>
                {groups.map((g) => (
                  <th key={g.key} className="num">
                    {g.label.replace(" Ratios", "")}
                  </th>
                ))}
                <th className="num">Alpha</th>
                <th className="num">Beta</th>
                <th className="num">Std dev</th>
                <th className="num">Max DD</th>
              </tr>
            </thead>
            <tbody>
              {data.results.map((f) => (
                <ScorecardRowView
                  key={f.scheme_code}
                  fund={f}
                  params={params}
                  groups={groups}
                  expanded={expandedFund === f.scheme_code}
                  onExpand={() => onExpandFund(f.scheme_code)}
                />
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}

function ScorecardRowView({
  fund,
  params,
  groups,
  expanded,
  onExpand,
}: {
  fund: ScorecardRow;
  params: ScorecardResponse["parameters"];
  groups: ScorecardResponse["groups"];
  expanded: boolean;
  onExpand: () => void;
}) {
  const colSpan = 7 + groups.length;
  return (
    <>
      <tr className={expanded ? "is-picked" : ""}>
        <td className="col-rank">{fund.rank ?? "—"}</td>
        <td className="col-name">
          <button
            type="button"
            className="fund-name-link"
            onClick={onExpand}
            title="Show how this score was built"
          >
            <FundName name={fund.scheme_name} code={fund.scheme_code} />
          </button>
          {/* A fund missing some metric is scored on what it has; say so
              rather than letting it look like a like-for-like comparison. */}
          {fund.coverage < 0.999 && (
            <span className="coverage-flag" title="Some parameters had no data for this fund">
              {Math.round(fund.coverage * 100)}% scored
            </span>
          )}
        </td>
        <td className="num">
          <span className={scoreToneClass(fund.score)}>
            {fund.score == null ? "—" : fund.score.toFixed(1)}
          </span>
        </td>
        {groups.map((g) => (
          <td key={g.key} className="num">
            {fund.group_scores?.[g.key] == null
              ? "—"
              : (fund.group_scores[g.key] as number).toFixed(0)}
          </td>
        ))}
        <td className={`num ${(fund.alpha ?? 0) >= 0 ? "pos" : "neg"}`}>
          {NUM(fund.alpha)}
        </td>
        <td className="num">{NUM(fund.beta)}</td>
        <td className="num">{NUM(fund.std_dev_pct)}%</td>
        <td className="num neg">{NUM(fund.max_drawdown_pct)}%</td>
      </tr>
      {expanded && (
        <tr className="score-detail-row">
          <td colSpan={colSpan}>
            <div className="score-detail">
              <div className="score-detail-title">
                How {fundLabel(fund.scheme_name, fund.scheme_code)}&apos;s {fund.score?.toFixed(1)} was built
              </div>
              <table className="score-detail-table">
                <thead>
                  <tr>
                    <th>Parameter</th>
                    <th className="num">Value</th>
                    <th className="num">Percentile</th>
                    <th className="num">Weight</th>
                    <th className="num">Contribution</th>
                  </tr>
                </thead>
                <tbody>
                  {params
                    .filter((p) => fund.parameters?.[p.key])
                    .map((p) => {
                      const c = fund.parameters[p.key];
                      return (
                        <tr key={p.key}>
                          <td>
                            {p.label}
                            <span className="weight-dir">
                              {p.higher_better ? "higher better" : "lower better"}
                            </span>
                          </td>
                          <td className="num">{NUM(c.value)}</td>
                          <td className="num">
                            <span className={scoreToneClass(c.score)}>
                              {c.score == null ? "—" : c.score.toFixed(0)}
                            </span>
                          </td>
                          <td className="num">{c.weight.toFixed(3)}</td>
                          <td className="num">{NUM(c.contribution)}</td>
                        </tr>
                      );
                    })}
                </tbody>
              </table>
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

function Stat({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone?: "good" | "bad";
}) {
  return (
    <div className="screener-stat">
      <span className="screener-stat-label">{label}</span>
      <span className={`screener-stat-value ${tone ? `tone-${tone}` : ""}`}>
        {value}
      </span>
    </div>
  );
}

/**
 * Rebuild a CustomQuartiles payload from the per-fund cache.
 *
 * THE POINT: the server returns each fund's history as an array indexed
 * against that request's period_labels. Rows fetched in different requests
 * can therefore have different label sets — a fund fetched alone may even
 * come back with none. Concatenating those arrays would silently shift
 * columns, so every row is re-indexed here against the UNION of all labels
 * currently in the basket. A fund with no value for a period gets null,
 * which is exactly how the table already renders "not ranked".
 *
 * Order follows the basket's own order, then the same rank-first sort the
 * server applies, so adding a fund does not reshuffle the table.
 */
type Quartile = 1 | 2 | 3 | 4 | null;

/** One fund's cached history, stored by period label rather than by index. */
type BasketCacheEntry = {
  fund: QuartileFundRow & { category?: string | null };
  byPeriod: Map<string, { q: Quartile; r: number | null }>;
};

function buildFromCache(
  basket: FundSearchHit[],
  cache: Map<string, BasketCacheEntry>,
  cadence: string,
  periods: number
): CustomQuartiles {
  const labels = new Set<string>();
  for (const f of basket) {
    const entry = cache.get(f.scheme_code);
    if (entry) for (const label of entry.byPeriod.keys()) labels.add(label);
  }
  // Calendar labels ("2026-Q3", "2026-09", "2026") all sort chronologically
  // as plain strings.
  const period_labels = [...labels].sort();

  const all_funds = basket.flatMap((f) => {
    const entry = cache.get(f.scheme_code);
    if (!entry) return [];
    const history = period_labels.map((l) => entry.byPeriod.get(l)?.q ?? null);
    const returns = period_labels.map((l) => entry.byPeriod.get(l)?.r ?? null);
    return [{ ...entry.fund, history, returns }];
  });

  all_funds.sort((a, b) => {
    const ar = a.rank ?? Number.POSITIVE_INFINITY;
    const br = b.rank ?? Number.POSITIVE_INFINITY;
    return ar - br;
  });

  return {
    cadence,
    periods,
    period_labels,
    all_funds,
    count: all_funds.length,
  };
}

/**
 * Placeholder rows shown while a table loads.
 *
 * A skeleton rather than a spinner or a line of text: the table's shape
 * stays on screen, so switching asset class or category does not collapse
 * the layout and then push it back — the page height barely moves, and the
 * eye keeps its place.
 */
function TableSkeleton({
  rows = 8,
  cols = 4,
}: {
  rows?: number;
  cols?: number;
}) {
  return (
    <div className="skeleton-table" aria-busy="true" aria-live="polite">
      <span className="sr-only">Loading…</span>
      {Array.from({ length: rows }).map((_, r) => (
        <div className="skeleton-row" key={r}>
          {Array.from({ length: cols }).map((_, c) => (
            <span
              className="skeleton-cell"
              key={c}
              // Staggered so the shimmer reads as one sweep across the row
              // instead of every block pulsing in lockstep.
              style={{ animationDelay: `${(r * cols + c) * 45}ms` }}
            />
          ))}
        </div>
      ))}
    </div>
  );
}

/**
 * The Quartile tab's main table: one row per fund, one column per period
 * (latest first, left to right) — each cell a Q-pill for that period,
 * mirroring the reference mf-research-qr dashboard's Quartile Ranking
 * table. Fund's own return for that period is in the pill's tooltip, same
 * as the reference — a bare "Q3" invites comparison against whatever
 * return is shown elsewhere (the fund's LATEST return), and a fund can be
 * top for one period and bottom for another.
 */
const MONTH_NAMES = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun",
  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];

/**
 * get_fund_quartile_journey labels each point with the CALENDAR period it
 * ranks — "2026-Q3", "2026-09" or "2026" — so a column header is just that
 * label spelled out. No date arithmetic: the period IS the label.
 */
function periodRangeLabel(period: string): string {
  // Quarters read as the months they cover ("Jan – Mar 2026") rather than
  // "Q1 2026", so the header says what was measured without the reader
  // having to map quarter numbers to months.
  const quarter = /^(\d{4})-Q([1-4])$/.exec(period);
  if (quarter) {
    const first = (Number(quarter[2]) - 1) * 3;
    return `${MONTH_NAMES[first]} – ${MONTH_NAMES[first + 2]} ${quarter[1]}`;
  }

  const month = /^(\d{4})-(\d{2})$/.exec(period);
  if (month) return `${MONTH_NAMES[Number(month[2]) - 1]} ${month[1]}`;

  return period; // annual — already just the year
}

function QuartileHistoryTable({
  funds,
  periodLabels,
  selected,
  onToggle,
  onFundClick,
  showCategory = false,
}: {
  funds: (QuartileFundRow & { category?: string | null })[];
  periodLabels: string[];
  selected: string[];
  onToggle: (code: string) => void;
  onFundClick: (code: string, name: string) => void;
  /** Custom baskets span categories, and a Q means nothing without knowing
   *  which peer group produced it — so that column appears only there. */
  showCategory?: boolean;
}) {
  // Columns run latest -> oldest, left to right, matching the reference
  // table and reading naturally as "most recent first".
  const order = periodLabels.map((_, i) => i).reverse();

  return (
    <table className="screener-table quartile-history-table">
      <thead>
        <tr>
          <th className="col-pick" />
          <th className="col-rank">#</th>
          <th>Fund</th>
          {showCategory && <th className="col-category">Category</th>}
          {order.map((i) => (
            <th key={periodLabels[i]} className="col-quartile" title={periodLabels[i]}>
              {periodRangeLabel(periodLabels[i])}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {funds.map((f) => (
          <tr key={f.scheme_code} className={selected.includes(String(f.scheme_code)) ? "is-picked" : ""}>
            <td className="col-pick">
              <input
                type="checkbox"
                id={`pick-quartile-${f.scheme_code}`}
                checked={selected.includes(String(f.scheme_code))}
                onChange={() => onToggle(String(f.scheme_code))}
                aria-label={`Select ${fundLabel(f.scheme_name, f.scheme_code)}`}
              />
            </td>
            <td className="col-rank">{f.rank ?? "—"}</td>
            <td className="col-name">
              <button
                type="button"
                className="fund-name-link"
                onClick={() => onFundClick(f.scheme_code, fundLabel(f.scheme_name, f.scheme_code))}
                title="See this fund's quartile trend"
              >
                <FundName name={f.scheme_name} code={f.scheme_code} />
              </button>
            </td>
            {showCategory && (
              <td className="col-category">{f.category ?? "—"}</td>
            )}
            {order.map((i) => {
              const q = f.history[i] ?? null;
              const ret = f.returns[i] ?? null;
              const label = periodLabels[i];
              const tip =
                q == null
                  ? `${label}: not ranked (no return for this period)`
                  : ret != null
                    ? `${label}: ${ret >= 0 ? "+" : ""}${ret.toFixed(2)}% → Q${q}`
                    : `${label}: Q${q}`;
              return (
                <td key={label} className="col-quartile" title={tip}>
                  <span className={quartilePillClass(q)}>{q ? `Q${q}` : "−"}</span>
                </td>
              );
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/**
 * Popup shown when a fund's name is clicked in the Quartile tab. Fetches
 * get_fund_quartile_journey (via /screener/quartile-journey) for that one
 * fund and renders its quartile-per-period history as a pill strip, oldest
 * to newest — the same q-pill language as the table, just one fund
 * traced over time instead of a category ranked at one moment.
 */
function JourneyModal({
  fund,
  journey,
  loading,
  error,
  cadence,
  periods,
  onCadenceChange,
  onPeriodsChange,
  onClose,
}: {
  fund: { code: string; name: string };
  journey: QuartileJourney | null;
  loading: boolean;
  error: string | null;
  cadence: string;
  periods: number;
  onCadenceChange: (c: string) => void;
  onPeriodsChange: (p: number) => void;
  onClose: () => void;
}) {
  return (
    <div className="journey-overlay" onClick={onClose}>
      <div className="journey-modal" onClick={(e) => e.stopPropagation()}>
        <div className="journey-head">
          <div>
            <h2 className="journey-title">{fund.name}</h2>
            <p className="journey-sub">
              {journey?.category ?? "—"} · quartile trend, oldest → newest
            </p>
          </div>
          <button className="journey-close" onClick={onClose} aria-label="Close">
            ×
          </button>
        </div>

        <div className="journey-controls">
          <label className="screener-field">
            <span>Cadence</span>
            <select value={cadence} onChange={(e) => onCadenceChange(e.target.value)}>
              {JOURNEY_CADENCES.map((c) => (
                <option key={c.value} value={c.value}>
                  {c.label}
                </option>
              ))}
            </select>
          </label>
          <label className="screener-field">
            <span>Periods</span>
            <select value={periods} onChange={(e) => onPeriodsChange(Number(e.target.value))}>
              {JOURNEY_PERIOD_COUNTS.map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </label>
        </div>

        {loading ? (
          <p className="screener-empty">Loading trend…</p>
        ) : error ? (
          <p className="screener-error">{error}</p>
        ) : !journey || journey.points.length === 0 ? (
          <p className="screener-empty">
            No ranked history over the last {periods} {cadence}s.
          </p>
        ) : (
          <>
            <JourneyChart points={journey.points} />
            <p className="journey-foot">
              Each point ranks the fund's calendar-{cadence} return against its {journey.category}{" "}
              peers — {journey.count} period{journey.count === 1 ? "" : "s"}.
            </p>
          </>
        )}
      </div>
    </div>
  );
}

// Q1 at the top, Q4 at the bottom — same inverted convention as the
// reference dashboard's Quartile Journey chart, since "good" reads as "up".
const CHART_Q_COLOR: Record<1 | 2 | 3 | 4, string> = {
  1: "var(--q1)",
  2: "var(--q2)",
  3: "var(--q3)",
  4: "var(--q4)",
};

/**
 * Inline SVG line chart tracing one fund's quartile across the points
 * get_fund_quartile_journey returned. No charting library: this is the only
 * chart on the Quartile tab, and an SVG polyline is enough for 4 fixed rows.
 */
function JourneyChart({ points }: { points: JourneyPoint[] }) {
  const W = 600;
  const H = 220;
  const padL = 34;
  const padR = 16;
  const padT = 16;
  const padB = 34;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const n = points.length;
  const x = (i: number) => (n <= 1 ? padL + plotW / 2 : padL + (i / (n - 1)) * plotW);
  // Quartile 1..4 -> band centers, evenly spaced, Q1 on top.
  const y = (q: number) => padT + ((q - 0.5) / 4) * plotH;

  // Only ranked points plot and connect; a gap (unranked period) breaks the
  // line rather than interpolating through it, like the reference chart.
  const ranked = points
    .map((p, i) => ({ ...p, i }))
    .filter((p) => p.quartile != null) as (JourneyPoint & { i: number; quartile: 1 | 2 | 3 | 4 })[];

  const segments: { from: (typeof ranked)[number]; to: (typeof ranked)[number] }[] = [];
  for (let k = 1; k < ranked.length; k++) {
    if (ranked[k].i === ranked[k - 1].i + 1) {
      segments.push({ from: ranked[k - 1], to: ranked[k] });
    }
  }

  // Thin out X labels so they don't collide when there are many points.
  const labelEvery = n > 10 ? Math.ceil(n / 8) : 1;

  return (
    <svg
      className="journey-chart"
      viewBox={`0 0 ${W} ${H}`}
      role="img"
      aria-label="Quartile trend over time"
    >
      {/* Q1–Q4 band backgrounds + row labels */}
      {[1, 2, 3, 4].map((q) => (
        <g key={q}>
          <rect
            x={padL}
            y={padT + ((q - 1) / 4) * plotH}
            width={plotW}
            height={plotH / 4}
            className={`journey-band journey-band-q${q}`}
          />
          <text x={padL - 8} y={y(q)} className="journey-band-label" textAnchor="end" dy="0.32em">
            Q{q}
          </text>
        </g>
      ))}

      {/* Connecting line, one segment per unbroken run of ranked points */}
      {segments.map((s, i) => (
        <line
          key={i}
          x1={x(s.from.i)}
          y1={y(s.from.quartile)}
          x2={x(s.to.i)}
          y2={y(s.to.quartile)}
          className="journey-line"
        />
      ))}

      {/* Points + X labels */}
      {points.map((p, i) => (
        <g key={p.period}>
          {p.quartile != null && (
            <circle
              cx={x(i)}
              cy={y(p.quartile)}
              r={5}
              fill={CHART_Q_COLOR[p.quartile]}
              className="journey-dot"
            >
              <title>
                {periodRangeLabel(p.period)}:{" "}
                {p.return_pct == null
                  ? "not ranked"
                  : `${p.return_pct >= 0 ? "+" : ""}${p.return_pct.toFixed(2)}% → Q${p.quartile} of ${
                      p.peer_count ?? "?"
                    } peers`}
              </title>
            </circle>
          )}
          {i % labelEvery === 0 && (
            <text x={x(i)} y={H - 10} className="journey-x-label" textAnchor="middle">
              {periodRangeLabel(p.period)}
            </text>
          )}
        </g>
      ))}
    </svg>
  );
}

/** Small oldest→newest quartile-history strip, reused across the panels. */
function HistoryStrip({ history }: { history: (number | null)[] }) {
  return (
    <div className="history-strip">
      {history.map((q, i) => (
        <span key={i} className={quartilePillClass(q)} title={q ? `Q${q}` : "unranked"}>
          {q ?? ""}
        </span>
      ))}
    </div>
  );
}

/**
 * The category-wide insight panels below the Quartile table: Most
 * Consistent, Most Volatile, then Best/Worst — mirroring the reference
 * mf-research-qr dashboard's Quartile Ranking tab, fed by
 * /screener/quartile-insights (quartile_insights.quartile_journeys() on
 * the backend). Display-only, same as the rest of the Quartile tab: none
 * of this reaches ScreenerContext/the chat agent.
 */
/** One fund's row for Q1 Strike Rate — simpler than
 *  ConsistentRow/VolatileRow: a single headline stat, no bar, no 3-stat row. */
interface RankedStatEntry {
  code: string;
  name: string;
  history: (number | null)[];
  value: number; // strike rate, 0-1
}

/**
 * Extra client-side insights derived from the same all_funds histories the
 * table already has — Fallen Angels / Rising Stars (ported verbatim from
 * quartile_journeys' sibling logic in the reference QuartileRanking.tsx),
 * Q1 Strike Rate, and the Q1 Persistence trend.
 * Kept out of the backend (screener.py) since none of it needs another MCP
 * call — it's pure derivation from history[] already in memory.
 */
function useExtraQuartileInsights(insights: QuartileInsights | null) {
  return useMemo(() => {
    if (!insights || insights.all_funds.length === 0) return null;
    const funds = insights.all_funds;
    const n = insights.period_labels.length;

    // Q1 Strike Rate — % of non-null periods in Q1, top 5, min 4 periods.
    const strikeRate: RankedStatEntry[] = funds
      .map((f) => {
        const valid = f.history.filter((q) => q !== null);
        const q1cnt = f.history.filter((q) => q === 1).length;
        return {
          code: f.scheme_code,
          name: fundLabel(f.scheme_name, f.scheme_code),
          history: f.history,
          value: valid.length > 0 ? q1cnt / valid.length : 0,
          total: valid.length,
        };
      })
      .filter((x) => x.total >= 4)
      .sort((a, b) => b.value - a.value)
      .slice(0, 5);

    // Fallen Angels / Rising Stars — same window as the reference: the 6
    // periods before the latest 3, then those latest 3.
    const RECENT_N = 3;
    const PAST_N = 6;
    const PAST_MIN = 5;
    const lookback = Math.min(n, RECENT_N + PAST_N);
    const splitWindow = (qs: (number | null)[]) => {
      const w = qs.slice(-lookback);
      return {
        past: w.slice(0, Math.max(0, w.length - RECENT_N)).filter((q) => q !== null) as number[],
        recent: w.slice(-RECENT_N).filter((q) => q !== null) as number[],
      };
    };

    const fallenAngels = funds
      .map((f) => {
        const { past, recent } = splitWindow(f.history);
        return {
          code: f.scheme_code,
          name: fundLabel(f.scheme_name, f.scheme_code),
          history: f.history,
          pastLen: past.length,
          qualifies:
            past.length >= PAST_MIN &&
            past.every((q) => q <= 2) &&
            recent.length === RECENT_N &&
            recent.every((q) => q >= 3),
        };
      })
      .filter((x) => x.qualifies)
      .sort((a, b) => b.pastLen - a.pastLen)
      .slice(0, 5);

    const risingStars = funds
      .map((f) => {
        const { past, recent } = splitWindow(f.history);
        return {
          code: f.scheme_code,
          name: fundLabel(f.scheme_name, f.scheme_code),
          history: f.history,
          pastLen: past.length,
          qualifies:
            past.length >= PAST_MIN &&
            past.every((q) => q >= 3) &&
            recent.length === RECENT_N &&
            recent.every((q) => q !== null && q <= 2),
        };
      })
      .filter((x) => x.qualifies)
      .sort((a, b) => b.pastLen - a.pastLen)
      .slice(0, 5);

    // Q1 Persistence Rate — % of funds that were Q1 last period and stayed
    // Q1/Q2 this period, one value per period transition.
    const persistenceTrend: (number | null)[] = insights.period_labels.map((_, i) => {
      if (i === 0) return null;
      let prevQ1Count = 0;
      let retainedCount = 0;
      funds.forEach((f) => {
        const prevQ = f.history[i - 1];
        const currQ = f.history[i];
        if (prevQ === 1) {
          prevQ1Count++;
          if (currQ === 1 || currQ === 2) retainedCount++;
        }
      });
      return prevQ1Count > 0 ? (retainedCount / prevQ1Count) * 100 : null;
    });

    return { strikeRate, fallenAngels, risingStars, persistenceTrend };
  }, [insights]);
}

/**
 * The category-wide insight panels below the Quartile table: Most
 * Consistent, Most Volatile, Best/Worst, Fallen Angels/Rising Stars, Q1
 * Strike Rate, and Q1 Persistence — mirroring the
 * reference mf-research-qr dashboard's Quartile Ranking tab, fed by
 * /screener/quartile-insights (quartile_insights.quartile_journeys() on
 * the backend) plus client-side derivation from the same histories.
 * Display-only, same as the rest of the Quartile tab: none of this reaches
 * ScreenerContext/the chat agent.
 */
function QuartileInsightPanels({
  insights,
  loading,
  error,
  onFundClick,
}: {
  insights: QuartileInsights | null;
  loading: boolean;
  error: string | null;
  onFundClick: (code: string, name: string) => void;
}) {
  const extra = useExtraQuartileInsights(insights);

  if (loading) {
    return (
      <div className="insights-loading">
        <p className="screener-empty">
          Building category insights — one call per fund, can take under a minute the first time
          for a new category…
        </p>
      </div>
    );
  }
  if (error) {
    return <p className="screener-error">{error}</p>;
  }
  if (!insights) return null;

  const { period_labels, consistent, volatile, best, worst, min_periods: minPeriods } = insights;

  return (
    <div className="insights-wrap">
      {period_labels.length > 1 && (
        <div className="insights-range">
          Quartile boxes read left → right, oldest to newest
          <span className="hi">
            {" "}
            ({period_labels[0].slice(0, 7)} → {period_labels[period_labels.length - 1].slice(0, 7)})
          </span>
        </div>
      )}

      <div className="insights-grid">
        <InsightPanel
          title="Most Consistent Performers"
          subtitle={`Mostly Q1/Q2 across ${minPeriods}+ periods, and not among the biggest swingers`}
          accent="q1"
          count={consistent.length}
          empty={`Need at least ${minPeriods} completed periods.`}
        >
          {consistent.map((entry, i) => (
            <ConsistentRow key={entry.scheme_code} entry={entry} rank={i + 1} onFundClick={onFundClick} />
          ))}
        </InsightPanel>

        <InsightPanel
          title="Most Volatile Performers"
          subtitle="Swung between Q1/Q2 and Q3/Q4 — the most rank crossings"
          accent="q2"
          count={volatile.length}
          empty={`Need at least ${minPeriods} completed periods.`}
        >
          {volatile.map((entry, i) => (
            <VolatileRow key={entry.scheme_code} entry={entry} rank={i + 1} onFundClick={onFundClick} />
          ))}
        </InsightPanel>
      </div>

      {(best.length > 0 || worst.length > 0) && (
        <div className="insights-grid">
          <ExtremeTable
            title="Best — mostly Q1 / Q2"
            rows={best}
            colorClass="tone-good"
            shareKey="top_share"
            shareLabel="In Q1/Q2"
            minPeriods={minPeriods}
            onFundClick={onFundClick}
          />
          <ExtremeTable
            title="Worst — mostly Q3 / Q4"
            rows={worst}
            colorClass="tone-bad"
            shareKey="bottom_share"
            shareLabel="In Q3/Q4"
            minPeriods={minPeriods}
            onFundClick={onFundClick}
          />
        </div>
      )}

      {extra && (
        <>
          <div className="insights-grid">
            <InsightPanel
              title="Fallen Angels"
              subtitle="Unbroken Q1/Q2 for the earlier stretch, then Q3/Q4 for the last 3 periods"
              accent="q4"
              count={extra.fallenAngels.length}
              empty="No fallen angels detected — previous top performers are holding up."
            >
              {extra.fallenAngels.map((entry, i) => (
                <TrendFlagRow
                  key={entry.code}
                  name={entry.name}
                  history={entry.history}
                  rank={i + 1}
                  tag={`${entry.pastLen} periods unbroken in Q1/Q2`}
                  tagClass="tone-bad"
                  onFundClick={() => onFundClick(entry.code, entry.name)}
                />
              ))}
            </InsightPanel>

            <InsightPanel
              title="Rising Stars"
              subtitle="Unbroken Q3/Q4 for the earlier stretch, then Q1/Q2 for the last 3 periods"
              accent="q1"
              count={extra.risingStars.length}
              empty="No rising stars detected yet — check back after the next period."
            >
              {extra.risingStars.map((entry, i) => (
                <TrendFlagRow
                  key={entry.code}
                  name={entry.name}
                  history={entry.history}
                  rank={i + 1}
                  tag={`${entry.pastLen} periods unbroken in Q3/Q4`}
                  tagClass="tone-good"
                  onFundClick={() => onFundClick(entry.code, entry.name)}
                />
              ))}
            </InsightPanel>
          </div>

          <div className="insights-grid">
            <InsightPanel
              title="Q1 Strike Rate"
              subtitle="% of periods ranked in the top 25% — higher is better"
              accent="q1"
              count={extra.strikeRate.length}
              empty="Need at least 4 completed periods."
            >
              {extra.strikeRate.map((entry, i) => (
                <StatLeaderRow
                  key={entry.code}
                  name={entry.name}
                  rank={i + 1}
                  value={`${Math.round(entry.value * 100)}%`}
                  onFundClick={() => onFundClick(entry.code, entry.name)}
                />
              ))}
            </InsightPanel>

            <PersistencePanel trend={extra.persistenceTrend} periodLabels={period_labels} />
          </div>
        </>
      )}
    </div>
  );
}

function InsightPanel({
  title,
  subtitle,
  accent,
  count,
  empty,
  children,
}: {
  title: string;
  subtitle: string;
  accent: "q1" | "q2" | "q4";
  count: number;
  empty: string;
  children: React.ReactNode;
}) {
  return (
    <div className={`insight-panel insight-panel-${accent}`}>
      <div className="insight-panel-head">
        <div>
          <div className="insight-panel-title">{title}</div>
          <div className="insight-panel-sub">{subtitle}</div>
        </div>
        <span className="insight-panel-count">{count} funds</span>
      </div>
      <div className="insight-panel-body">
        {count === 0 ? <p className="screener-empty">{empty}</p> : children}
      </div>
    </div>
  );
}

function ConsistentRow({
  entry,
  rank,
  onFundClick,
}: {
  entry: JourneyInsightEntry;
  rank: number;
  onFundClick: (code: string, name: string) => void;
}) {
  const q1Pct = Math.round(entry.pct_q1 * 100);
  const topPct = Math.round(entry.top_share * 100);
  return (
    <div className="insight-row">
      <span className="insight-rank">{rank}</span>
      <div className="insight-row-body">
        <button
          type="button"
          className="fund-name-link"
          onClick={() => onFundClick(entry.scheme_code, fundLabel(entry.scheme_name, entry.scheme_code))}
        >
          <FundName name={entry.scheme_name} code={entry.scheme_code} />
        </button>
        <div className="insight-stats">
          <span>
            In Q1/Q2: <strong className="tone-good">{topPct}%</strong>
          </span>
          <span>
            Avg Q: <strong>{entry.avg_quartile.toFixed(2)}</strong>
          </span>
          <span>
            Q1 Rate: <strong className={q1Pct >= 50 ? "tone-good" : ""}>{q1Pct}%</strong>
          </span>
        </div>
        <div className="insight-bar">
          <div className="insight-bar-fill" style={{ width: `${q1Pct}%` }} />
        </div>
        <HistoryStrip history={entry.history} />
      </div>
    </div>
  );
}

function VolatileRow({
  entry,
  rank,
  onFundClick,
}: {
  entry: JourneyInsightEntry;
  rank: number;
  onFundClick: (code: string, name: string) => void;
}) {
  return (
    <div className="insight-row">
      <span className="insight-rank">{rank}</span>
      <div className="insight-row-body">
        <button
          type="button"
          className="fund-name-link"
          onClick={() => onFundClick(entry.scheme_code, fundLabel(entry.scheme_name, entry.scheme_code))}
        >
          <FundName name={entry.scheme_name} code={entry.scheme_code} />
        </button>
        <div className="insight-stats">
          <span>
            Crossings: <strong className="tone-warn">{entry.crossings}</strong>
            <span className="dim"> / {entry.periods - 1}</span>
          </span>
          <span>
            Top half: <strong>{Math.round(entry.top_share * 100)}%</strong>
          </span>
        </div>
        <HistoryStrip history={entry.history} />
      </div>
    </div>
  );
}

/** Fallen Angels / Rising Stars row: name, a colored reversal tag, history. */
function TrendFlagRow({
  name,
  history,
  rank,
  tag,
  tagClass,
  onFundClick,
}: {
  name: string;
  history: (number | null)[];
  rank: number;
  tag: string;
  tagClass: "tone-good" | "tone-bad";
  onFundClick: () => void;
}) {
  return (
    <div className="insight-row">
      <span className="insight-rank">{rank}</span>
      <div className="insight-row-body">
        <div className="insight-row-head">
          <button type="button" className="fund-name-link" onClick={onFundClick}>
            {name}
          </button>
          <span className={`insight-flag-tag ${tagClass}`}>{tag}</span>
        </div>
        <HistoryStrip history={history} />
      </div>
    </div>
  );
}

/** Q1 Strike Rate row: name + one headline stat. */
function StatLeaderRow({
  name,
  rank,
  value,
  onFundClick,
}: {
  name: string;
  rank: number;
  value: string;
  onFundClick: () => void;
}) {
  return (
    <div className="insight-leader-row">
      <span className="insight-rank">{rank}</span>
      <button type="button" className="fund-name-link insight-leader-name" onClick={onFundClick}>
        {name}
      </button>
      <strong className="insight-leader-value">{value}</strong>
    </div>
  );
}

/**
 * Q1 Persistence Rate — a small sparkline of what % of last period's Q1
 * funds stayed in Q1/Q2 this period, one bar per period transition.
 */
function PersistencePanel({
  trend,
  periodLabels,
}: {
  trend: (number | null)[];
  periodLabels: string[];
}) {
  const valid = trend.filter((v): v is number => v != null);
  const avg = valid.length > 0 ? valid.reduce((s, v) => s + v, 0) / valid.length : null;

  return (
    <div className="insight-panel insight-panel-q1">
      <div className="insight-panel-head">
        <div>
          <div className="insight-panel-title">
            <span aria-hidden="true">📊</span> Q1 Persistence Rate
          </div>
          <div className="insight-panel-sub">% of last period&apos;s Q1 funds that stayed Q1/Q2</div>
        </div>
        {avg != null && (
          <span className="insight-panel-count">avg {Math.round(avg)}%</span>
        )}
      </div>
      <div className="insight-panel-body">
        {valid.length === 0 ? (
          <p className="screener-empty">Need at least 2 completed periods.</p>
        ) : (
          <div className="persistence-bars">
            {trend.map((v, i) => (
              <div
                key={periodLabels[i] ?? i}
                className="persistence-bar"
                title={
                  v == null
                    ? `${periodLabels[i]?.slice(0, 7) ?? ""}: n/a`
                    : `${periodLabels[i]?.slice(0, 7) ?? ""}: ${Math.round(v)}% retained`
                }
              >
                <div className="persistence-bar-track">
                  <div
                    className="persistence-bar-fill"
                    style={{ height: v == null ? "0%" : `${Math.max(4, v)}%` }}
                  />
                </div>
                <span className="persistence-bar-label">
                  {periodLabels[i] ? periodLabels[i].slice(2, 7) : ""}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function ExtremeTable({
  title,
  rows,
  colorClass,
  shareKey,
  shareLabel,
  minPeriods,
  onFundClick,
}: {
  title: string;
  rows: JourneyInsightEntry[];
  colorClass: "tone-good" | "tone-bad";
  shareKey: "top_share" | "bottom_share";
  shareLabel: string;
  minPeriods: number;
  onFundClick: (code: string, name: string) => void;
}) {
  return (
    <div className={`insight-panel insight-panel-extreme ${colorClass}`}>
      <div className="insight-panel-head insight-panel-head-plain">
        <span className={`insight-panel-title ${colorClass}`}>{title}</span>
        <span className="insight-panel-count">top {rows.length}</span>
      </div>
      {rows.length === 0 ? (
        <p className="screener-empty">Need at least {minPeriods} completed periods.</p>
      ) : (
        <table className="screener-table insight-extreme-table">
          <thead>
            <tr>
              <th className="col-rank">#</th>
              <th className="text-left">Fund</th>
              <th className="num">{shareLabel}</th>
              <th className="num">Avg Q</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((entry, i) => (
              <tr key={entry.scheme_code}>
                <td className="col-rank">{i + 1}</td>
                <td className="col-name">
                  <button
                    type="button"
                    className="fund-name-link"
                    onClick={() => onFundClick(entry.scheme_code, fundLabel(entry.scheme_name, entry.scheme_code))}
                  >
                    <FundName name={entry.scheme_name} code={entry.scheme_code} />
                  </button>
                  <HistoryStrip history={entry.history} />
                </td>
                <td className={`num ${colorClass}`}>{Math.round(entry[shareKey] * 100)}%</td>
                <td className="num">{entry.avg_quartile.toFixed(2)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
