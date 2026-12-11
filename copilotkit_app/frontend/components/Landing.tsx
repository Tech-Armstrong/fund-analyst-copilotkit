"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { QUICK_ACTIONS } from "@/lib/types";
import { ThemeToggle } from "@/components/ThemeToggle";
import { openCommandMenu, useShortcutLabel } from "@/components/CommandMenu";

/* ---------------------------------------------------------------------------
   Landing: a scroll-told story, after floo.design's "Landing Scroll Story"
   (MIT), re-imagined for fund research. The sky becomes a quiet grid lit
   from below, the grass a frosted mist the answer card rises out of; the
   tabs walk through what the analyst does.

   The whole story is drawn on a fixed 1280×820 design canvas, zoomed to fit
   the viewport and pinned while the page scrolls past. Two clocks drive it:
   time since load (the intro) and eased scroll progress (everything after).
   All figures are illustrative and seeded, so server and client agree.
   --------------------------------------------------------------------------- */

/** Placeholder footer links ("#" until the pages exist). */
const FOOTER_COLS: { title: string; links: [string, string][] }[] = [
  { title: "Product", links: [["Fund Screener", "/screener"], ["Ask the analyst", "#"], ["Past chats", "#"]] },
  { title: "Resources", links: [["Methodology", "#"], ["Data sources", "#"], ["FAQ", "#"]] },
  { title: "Company", links: [["About", "#"], ["Contact", "#"], ["Privacy", "#"]] },
];

const DW = 1280;
const DH = 820;
/** Where the folded header band ends, on the design canvas. */
const BAND_END = 246;

function seeded(seed: number) {
  let s = seed;
  return () => ((s = (s * 16807) % 2147483647) - 1) / 2147483646;
}

function walk(seed: number, n: number, drift: number, vol: number) {
  const r = seeded(seed);
  const out: number[] = [];
  let v = 100;
  for (let i = 0; i < n; i++) out.push((v += drift + (r() - 0.5) * vol));
  return out;
}

/* Chart series for the answer card and the Compare demo. */
const CN = 40;
const SERIES = [
  { key: "a", pts: walk(7, CN, 1.2, 4.6) },
  { key: "b", pts: walk(19, CN, 0.8, 4.2) },
  { key: "c", pts: walk(31, CN, 0.6, 3.2) },
];
function chartPaths(w: number, h: number) {
  const all = SERIES.flatMap((s) => s.pts);
  const lo = Math.min(...all);
  const hi = Math.max(...all);
  return SERIES.map((s) => ({
    key: s.key,
    d: s.pts
      .map((v, i) => `${i ? "L" : "M"}${((i / (CN - 1)) * w).toFixed(1)},${(h - 6 - ((v - lo) / (hi - lo)) * (h - 16)).toFixed(1)}`)
      .join(" "),
  }));
}
const CARD_CHART = chartPaths(440, 120);
const DEMO_CHART = chartPaths(440, 150);

const STEPS = [
  "Matched 2 funds and their benchmark",
  "Pulled 3 years of NAV history",
  "Computed returns, Sharpe and beta",
  "Built the chart and table",
];

const KPIS: [string, string, string][] = [
  ["24.1%", "3Y CAGR", "pos"],
  ["+4.3%", "Alpha vs index", "acc"],
  ["1.42", "Sharpe ratio", "ink"],
];

const SCREEN_ROWS: [string, string, number, string][] = [
  ["Large Cap Fund A", "18.4%", 0.92, "Q1"],
  ["Large Cap Fund B", "17.1%", 0.84, "Q1"],
  ["Large Cap Fund C", "15.9%", 0.76, "Q2"],
  ["Large Cap Fund D", "14.2%", 0.66, "Q2"],
  ["Large Cap Fund E", "12.8%", 0.57, "Q3"],
];

const SECTORS: [string, number][] = [
  ["Financials", 0.92],
  ["Industrials", 0.61],
  ["Consumer", 0.43],
  ["Technology", 0.34],
];

const query = (label: string) => QUICK_ACTIONS.find((q) => q.label === label)?.query ?? "";

const TABS = [
  {
    title: "Screens",
    sub: "Rank a whole category",
    head: "Screen the whole universe",
    text: "Rank every fund in a category on the weights you choose: returns, alpha, beta and quartile, against its benchmark.",
    cta: { kind: "link" as const, label: "Open the Screener", href: "/screener" },
  },
  {
    title: "Compares",
    sub: "Against the benchmark",
    head: "Side by side, honestly",
    text: "Funds against their benchmark and each other, over any period you name, with rolling returns, Sharpe and beta.",
    cta: { kind: "ask" as const, label: "Try a comparison", q: query("Benchmark Compare") },
  },
  {
    title: "Looks through",
    sub: "Holdings and overlap",
    head: "See what you actually own",
    text: "Holdings, sector mix and the overlap between funds, down to the stock, so two funds are never the same bet twice.",
    cta: { kind: "ask" as const, label: "Check an overlap", q: query("Portfolio Overlap") },
  },
  {
    title: "Shows its working",
    sub: "Charts, tables, exports",
    head: "Every number, traceable",
    text: "Each answer lists the steps it took, with charts and tables you can export to Excel or PNG and share as they are.",
    cta: { kind: "top" as const, label: "Ask your first question" },
  },
];
/** Scroll progress at which each tab starts. */
const TAB_AT = [0.42, 0.56, 0.7, 0.84];

/* ---------------------------------------------------------------------------
   The story's motion, applied straight to the DOM each frame (no re-renders).
   --------------------------------------------------------------------------- */
const cl = (v: number) => (v < 0 ? 0 : v > 1 ? 1 : v);
const span = (v: number, a: number, b: number) => cl((v - a) / (b - a));
const eo = (v: number) => 1 - Math.pow(1 - v, 3);
const eio = (v: number) => (v < 0.5 ? 4 * v * v * v : 1 - Math.pow(-2 * v + 2, 3) / 2);

function run(root: HTMLElement, story: HTMLElement, scroller: HTMLElement | null, still: boolean) {
  const $ = (k: string) => root.querySelector<HTMLElement>(`[data-fl="${k}"]`)!;
  const $$ = (k: string) => Array.from(root.querySelectorAll<HTMLElement>(`[data-fl="${k}"]`));
  const canvas = $("canvas");
  const hero = $("hero");
  const nav = $("nav");
  const lines = $$("h1line");
  const sub = $("sub");
  const ask = $("ask");
  const chips = $("chips");
  const hint = $("hint");
  const card = $("card");
  const mist = $("mist");
  const steps = $$("step");
  const summary = $("summary");
  const cardLines = $$("cardline");
  const kpis = $$("kpi");
  const h2 = $$("h2line");
  const panel = $("panel");
  const tabs = $$("tab");
  const bars = $$("bar");
  const copies = $$("copy");
  const pic = $("pic");
  const demos = $$("demo");
  // Per-demo internals.
  const rows = $$("row");
  const ask2 = $("d-ask");
  const look = $("d-look");
  const found = $("d-found");
  const demoLines = $$("demoline");
  const venn = $("d-venn");
  const secs = $$("sec");
  const ticks = $$("tick");
  const files = $$("file");
  const toast = $("d-toast");

  // Write a style only when it changes: most values sit still most frames,
  // and each write would otherwise make the browser restyle the element.
  const last = new WeakMap<HTMLElement, Record<string, string>>();
  const css = (el: HTMLElement, prop: string, value: string) => {
    let m = last.get(el);
    if (!m) last.set(el, (m = {}));
    if (m[prop] === value) return;
    m[prop] = value;
    el.style.setProperty(prop, value);
  };
  const shown = (el: HTMLElement, o: number) => {
    css(el, "opacity", o.toFixed(3));
    css(el, "pointer-events", o > 0.4 ? "auto" : "none");
    css(el, "visibility", o < 0.002 ? "hidden" : "visible");
  };
  const moveY = (el: HTMLElement, y: number) =>
    css(el, "transform", Math.abs(y) < 0.05 ? "none" : `translate3d(0,${y.toFixed(1)}px,0)`);
  /** Fade and rise in. Blur is kept for the few intro lines only: animating
      filters is what makes scroll stories stutter. */
  const rise = (el: HTMLElement, p: number, blur = 0, dy = 0, mult = 1) => {
    shown(el, p * mult);
    if (blur) css(el, "filter", still || p > 0.99 ? "none" : `blur(${((1 - p) * blur).toFixed(1)}px)`);
    moveY(el, (1 - p) * 10 + dy);
  };

  let lastTab = -1;
  const render = (V: number, q: number) => {
    /* --- Intro (time) and the hero folding into a header (scroll) --- */
    const open = eo(span(V, 0.1, 0.9));
    const fold = eio(span(q, 0.2, 0.32));
    // Clip rather than resize the hero: no layout work per frame.
    // The hero fills the screen; folded, it is a band with rounded corners
    // along its lower edge only.
    const cut = heroH - (heroH * open - (heroH - bandH) * fold);
    const r = (28 * fold).toFixed(1);
    css(hero, "clip-path", `inset(0 0 ${cut.toFixed(1)}px 0 round 0 0 ${r}px ${r}px)`);
    shown(nav, eo(span(V, 0.6, 0.95)));

    const textStay = 1 - eio(span(q, 0.015, 0.1));
    const lift = -110 * eio(span(q, 0, 0.12));
    rise(lines[0], eo(span(V, 1.0, 1.5)), 12, lift, textStay);
    rise(lines[1], eo(span(V, 1.2, 1.7)), 12, lift * 0.95, textStay);
    rise(sub, eo(span(V, 1.4, 1.85)), 0, lift * 0.9, textStay);
    rise(ask, eo(span(V, 1.6, 2.05)), 0, lift * 0.85, textStay);
    rise(chips, eo(span(V, 1.8, 2.2)), 0, lift * 0.8, textStay);
    shown(hint, span(V, 2.1, 2.5) * (1 - span(q, 0, 0.015)));

    /* --- The answer card rises out of the mist and does the work --- */
    const up = eo(span(V, 1.2, 2.0));
    const lifted = eio(span(q, 0.02, 0.13));
    const sink = eio(span(q, 0.17, 0.24));
    css(
      card,
      "transform",
      `translate3d(0,${(150 * (1 - up) - 330 * lifted + 420 * sink).toFixed(1)}px,0) scale(${(1 + lifted * 0.03).toFixed(4)})`
    );
    shown(card, up * (1 - span(q, 0.2, 0.25)));
    shown(mist, 1 - fold);
    steps.forEach((s, i) => rise(s, eo(span(q, 0.03 + i * 0.018, 0.05 + i * 0.018))));
    rise(summary, eo(span(q, 0.1, 0.125)));
    const draw = eio(span(q, 0.07, 0.13));
    cardLines.forEach((p) => css(p, "stroke-dashoffset", (1 - draw).toFixed(3)));
    kpis.forEach((k, i) => rise(k, eo(span(q, 0.055 + i * 0.015, 0.08 + i * 0.015))));

    /* --- Header band: the second headline --- */
    rise(h2[0], eo(span(q, 0.28, 0.33)));
    rise(h2[1], eo(span(q, 0.3, 0.35)));

    /* --- What it does: tabs, copy and a live demo per tab --- */
    const picIn = eo(span(q, 0.32, 0.4));
    shown(pic, picIn);
    moveY(pic, (1 - picIn) * 24);
    shown(panel, eo(span(q, 0.34, 0.4)));

    let active = 0;
    TAB_AT.forEach((at, i) => {
      const next = TAB_AT[i + 1] ?? 1.0001;
      if (q >= at - 0.035) active = i;
      css(bars[i], "transform", `scaleX(${span(q, at, next).toFixed(4)})`);
      const inn = i === 0 ? eo(span(q, 0.38, 0.44)) : eio(span(q, at - 0.035, at + 0.005));
      const out = i < TAB_AT.length - 1 ? eio(span(q, next - 0.035, next + 0.005)) : 0;
      const o = inn * (1 - out);
      shown(copies[i], o);
      moveY(copies[i], (1 - inn) * 12 - out * 14);
      shown(demos[i], o);
      moveY(demos[i], (1 - inn) * 16 - out * 10);
    });
    if (active !== lastTab) {
      lastTab = active;
      tabs.forEach((t, i) => {
        t.classList.toggle("is-on", i === active);
        t.setAttribute("aria-selected", String(i === active));
      });
    }

    // Screens: ranked rows arrive one by one.
    rows.forEach((r, i) => rise(r, eo(span(q, 0.43 + i * 0.012, 0.46 + i * 0.012))));
    // Compares: question, lookup, then the answer with its chart.
    rise(ask2, eo(span(q, 0.57, 0.59)), 0, -2);
    rise(look, eo(span(q, 0.595, 0.615)), 0, -4);
    rise(found, eo(span(q, 0.62, 0.65)));
    const d2 = eio(span(q, 0.625, 0.68));
    demoLines.forEach((p) => css(p, "stroke-dashoffset", (1 - d2).toFixed(3)));
    // Looks through: overlap, then sector weights grow.
    rise(venn, eo(span(q, 0.71, 0.74)));
    secs.forEach((s, i) => {
      const g = eo(span(q, 0.725 + i * 0.012, 0.76 + i * 0.012));
      css(s, "--g", g.toFixed(3));
      css(s, "opacity", (0.25 + 0.75 * g).toFixed(3));
    });
    // Shows its working: steps tick, files appear, saved.
    ticks.forEach((t, i) => rise(t, eo(span(q, 0.85 + i * 0.015, 0.87 + i * 0.015))));
    files.forEach((f, i) => rise(f, eo(span(q, 0.92 + i * 0.015, 0.95 + i * 0.015))));
    rise(toast, eo(span(q, 0.96, 0.99)));
  };

  /* --- Fit the canvas to the stage, and measure the story once --- */
  let storyTop = 0;
  let travel = 1;
  let heroH = DH;
  let bandH = BAND_END;
  const fit = () => {
    const stage = canvas.parentElement!;
    const z = Math.min(stage.clientWidth / DW, stage.clientHeight / DH) || 1;
    // The content stays on the centred design canvas; the gutters around
    // it (gx, gy, in canvas px) are where the hero and nav reach out to the
    // edges of the screen, so the page is full-bleed at any aspect ratio.
    const gx = Math.max(0, (stage.clientWidth / z - DW) / 2);
    const gy = Math.max(0, (stage.clientHeight / z - DH) / 2);
    canvas.style.zoom = String(z);
    canvas.style.left = `${gx}px`;
    canvas.style.top = `${gy}px`;
    canvas.style.setProperty("--gx", `${gx.toFixed(2)}px`);
    canvas.style.setProperty("--gy", `${gy.toFixed(2)}px`);
    heroH = DH + 2 * gy + 2; // the hero overhangs each edge by 1px
    bandH = BAND_END + gy + 1;
    const view = scroller ? scroller.clientHeight : window.innerHeight;
    storyTop = story.offsetTop;
    travel = Math.max(1, story.offsetHeight - view);
  };
  fit();
  canvas.style.visibility = "visible";

  // Scroll position alone gives progress: no layout reads while animating.
  const progress = () =>
    cl(((scroller ? scroller.scrollTop : window.scrollY) - storyTop) / travel);

  const scrollTarget: HTMLElement | Window = scroller ?? window;

  if (still) {
    // Reduced motion: no intro and no easing; scrolling still moves the story.
    const onScroll = () => render(9, progress());
    const onResize = () => {
      fit();
      onScroll();
    };
    scrollTarget.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onResize);
    onScroll();
    return {
      stop: () => {
        scrollTarget.removeEventListener("scroll", onScroll);
        window.removeEventListener("resize", onResize);
      },
    };
  }

  const t0 = performance.now();
  let target = progress();
  let eased = target;
  let raf = 0;
  render(0, eased); // paint the first frame now, so nothing flashes unstyled
  const tick = (now: number) => {
    const V = (now - t0) / 1000;
    target = progress();
    eased += (target - eased) * 0.14;
    if (Math.abs(target - eased) < 2e-4) eased = target;
    render(V, eased);
    // Sleep once the intro is over and the story has caught up with scrolling.
    raf = V < 2.6 || eased !== target ? requestAnimationFrame(tick) : 0;
  };
  const wake = () => {
    if (!raf) raf = requestAnimationFrame(tick);
  };
  let resizeT = 0;
  const onResize = () => {
    clearTimeout(resizeT);
    resizeT = window.setTimeout(() => {
      fit();
      wake();
    }, 100);
  };
  scrollTarget.addEventListener("scroll", wake, { passive: true });
  window.addEventListener("resize", onResize);
  raf = requestAnimationFrame(tick);
  return {
    stop: () => {
      cancelAnimationFrame(raf);
      clearTimeout(resizeT);
      scrollTarget.removeEventListener("scroll", wake);
      window.removeEventListener("resize", onResize);
    },
  };
}

/**
 * Landing shown before the first message. Submitting hands the query to the
 * caller, which opens it in the assistant bubble.
 */
export function Landing({
  onSubmit,
  onAsk,
  disabled,
  leaving,
}: {
  onSubmit: (query: string) => void;
  /** Open the assistant bubble without asking anything yet. */
  onAsk?: () => void;
  disabled?: boolean;
  leaving?: boolean;
}) {
  const [value, setValue] = useState("");
  const shortcut = useShortcutLabel();
  const rootRef = useRef<HTMLDivElement>(null);
  const storyRef = useRef<HTMLElement>(null);

  const submit = () => {
    const q = value.trim();
    if (!q || disabled) return;
    onSubmit(q);
    setValue(""); // the question now lives in the chat bubble
  };

  const scroller = () =>
    (rootRef.current?.closest(".landing-host") as HTMLElement | null) ?? null;

  /** Scroll the story to a point (0–1), e.g. when a tab is clicked. */
  const goTo = (p: number) => {
    const story = storyRef.current;
    if (!story) return;
    const sc = scroller();
    const view = sc ? sc.clientHeight : window.innerHeight;
    const top = story.offsetTop + p * (story.offsetHeight - view);
    (sc ?? window).scrollTo({ top, behavior: "smooth" });
  };

  const backToAsk = () => {
    goTo(0);
    setTimeout(() => document.getElementById("landing-query")?.focus({ preventScroll: true }), 500);
  };

  useEffect(() => {
    const root = rootRef.current;
    const story = storyRef.current;
    if (!root || !story) return;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const r = run(root, story, scroller(), still);
    return r.stop;
  }, []);

  return (
    <div ref={rootRef} className={`landing fl ${leaving ? "landing-leaving" : ""}`}>
      <section ref={storyRef} className="fl-story">
        <div className="fl-stage">
          <div className="fl-canvas" data-fl="canvas">
            {/* Hero: a grid lit from below, the answer card and the mist it rises from. */}
            <div className="fl-hero" data-fl="hero">
              <div className="fl-scene" data-fl="scene" aria-hidden="true">
                <div className="fl-light" />
                <div className="fl-grid" />
                <div className="fl-grain" />
              </div>

              <div className="fl-card" data-fl="card" aria-hidden="true">
                <div className="fl-card-bar">
                  <span className="fl-card-chip">
                    <span className="ex-logo">
                      <i />
                      <i />
                      <i />
                    </span>
                    <span>
                      <b>Midcap comparison</b>
                      <small>Example · illustrative data</small>
                    </span>
                  </span>
                  <span className="fl-card-page">
                    <span>Period:</span> 3 years
                  </span>
                </div>
                <div className="fl-card-cols">
                  <div className="fl-card-main">
                    <div className="fl-tile">
                      <div className="fl-tile-head">
                        <span>Midcap Fund A</span>
                        <span>vs Nifty Midcap 150 TRI</span>
                      </div>
                      <div className="fl-kpi-row">
                        {KPIS.map(([v, l, tone]) => (
                          <div key={l} className="fl-kpi" data-fl="kpi">
                            <b className={`fl-tone-${tone}`}>{v}</b>
                            <small>{l}</small>
                          </div>
                        ))}
                      </div>
                    </div>
                    <div className="fl-tile">
                      <div className="fl-tile-head">
                        <span>Growth of ₹100</span>
                        <span className="fl-legend">
                          <i className="fl-k-a" />
                          Fund A
                          <i className="fl-k-b" />
                          Fund B
                          <i className="fl-k-c" />
                          Index
                        </span>
                      </div>
                      <svg viewBox="0 0 440 120" className="fl-tile-chart">
                        {[0.33, 0.66].map((t) => (
                          <line key={t} x1="0" x2="440" y1={120 * t} y2={120 * t} className="fl-gridline" />
                        ))}
                        {CARD_CHART.slice()
                          .reverse()
                          .map((s) => (
                            <path
                              key={s.key}
                              d={s.d}
                              pathLength={1}
                              data-fl="cardline"
                              className={`fl-cline fl-cline-${s.key}`}
                            />
                          ))}
                      </svg>
                    </div>
                  </div>
                  <div className="fl-tile fl-thread">
                    <div className="fl-you">
                      <small>You</small>
                      Compare Midcap Fund A and B with their benchmark over 3 years
                    </div>
                    <ol className="fl-steps">
                      {STEPS.map((s) => (
                        <li key={s} data-fl="step">
                          <svg viewBox="0 0 12 12">
                            <path d="M2.5 6.2 5 8.6l4.5-5" />
                          </svg>
                          {s}
                        </li>
                      ))}
                    </ol>
                    <p className="fl-summary" data-fl="summary">
                      <strong>Fund A</strong> led, with the best risk-adjusted return. Both beat
                      the index.
                    </p>
                  </div>
                </div>
              </div>

              <div className="fl-mist" data-fl="mist" aria-hidden="true" />
            </div>

            <nav className="fl-nav" data-fl="nav">
              <span className="ex-brand">
                <span className="ex-logo" aria-hidden="true">
                  <i />
                  <i />
                  <i />
                </span>
                Fund Analyst
              </span>
              <div className="ex-nav-links fl-pill">
                <Link href="/screener">Screener</Link>
                <button type="button" className="fl-pill-btn ex-nav-kbd" onClick={openCommandMenu}>
                  Past chats
                  {shortcut.split(" ").map((k) => (
                    <kbd key={k}>{k}</kbd>
                  ))}
                </button>
                {onAsk && (
                  <button type="button" className="fl-pill-btn" onClick={onAsk}>
                    Ask the analyst
                  </button>
                )}
              </div>
              <div className="fl-nav-end">
                {/* No accounts yet: Get started takes you to the question box. */}
                <button type="button" className="fl-start" onClick={backToAsk}>
                  Get started
                </button>
                <ThemeToggle />
              </div>
            </nav>

<h1 className="fl-h1">
              <span data-fl="h1line">Hours of fund research.</span>
              <span data-fl="h1line" className="fl-h1-accent">
                Done in seconds.
              </span>
            </h1>
            <p className="fl-sub" data-fl="sub">
              Ask anything about Indian mutual funds. Your analyst screens, compares and
              checks the risk, then shows its working.
            </p>

            <div className="ex-ask fl-ask" data-fl="ask">
              <textarea
                id="landing-query"
                className="ex-input"
                rows={1}
                value={value}
                disabled={disabled}
                placeholder="Which large cap funds beat their benchmark over 3 years?"
                aria-label="Ask about mutual funds"
                onChange={(e) => setValue(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    submit();
                  }
                }}
              />
              <div className="ex-ask-foot">
                <span className="ex-ask-hint">
                  <kbd>Enter</kbd> to ask · <kbd>Shift</kbd> + <kbd>Enter</kbd> for a new line
                </span>
                <button className="ex-send" onClick={submit} disabled={disabled || !value.trim()}>
                  Analyse
                  <svg viewBox="0 0 16 16" aria-hidden="true">
                    <path d="M3 8h10M9 4l4 4-4 4" />
                  </svg>
                </button>
              </div>
            </div>

            <div className="ex-chips fl-chips" data-fl="chips">
              {QUICK_ACTIONS.slice(1, 6).map((qa) => (
                <button
                  key={qa.label}
                  className="ex-chip"
                  disabled={disabled}
                  onClick={() => onSubmit(qa.query)}
                  title={qa.query}
                >
                  {qa.label}
                </button>
              ))}
            </div>

            <div className="fl-hint" data-fl="hint" aria-hidden="true">
              <i />
            </div>

            <h2 className="fl-h2">
              <span data-fl="h2line">Your analyst does the work.</span>
              <span data-fl="h2line" className="fl-h2-soft">
                You get the answer, and how it got there.
              </span>
            </h2>

            {/* What it does: tabs and copy on the left. */}
            <section className="fl-panel" data-fl="panel" aria-label="What Fund Analyst does">
              <div className="fl-copies">
                {TABS.map((t) => (
                  <div key={t.title} className="fl-copy" data-fl="copy">
                    <h3>{t.head}</h3>
                    <p>{t.text}</p>
                    {t.cta.kind === "link" ? (
                      <Link href={t.cta.href} className="fl-cta">
                        {t.cta.label}
                      </Link>
                    ) : (
                      <button
                        type="button"
                        className="fl-cta"
                        disabled={disabled}
                        onClick={() => (t.cta.kind === "ask" ? onSubmit(t.cta.q) : backToAsk())}
                      >
                        {t.cta.label}
                      </button>
                    )}
                  </div>
                ))}
              </div>
              <div className="fl-tabs" role="tablist" aria-label="What it does">
                {TABS.map((t, i) => (
                  <button
                    key={t.title}
                    type="button"
                    role="tab"
                    className="fl-tab"
                    data-fl="tab"
                    onClick={() => goTo(TAB_AT[i] + 0.06)}
                  >
                    <b>{t.title}</b>
                    <small>{t.sub}</small>
                    <span className="fl-bar">
                      <i data-fl="bar" />
                    </span>
                  </button>
                ))}
              </div>
            </section>

            {/* A live demo per tab on the right. */}
            <section className="fl-pic" data-fl="pic" aria-hidden="true">
              <div className="fl-pic-scene" data-fl="picscene">
                <div className="fl-light" />
                <div className="fl-grid" />
                <div className="fl-grain" />
              </div>

              <div className="fl-glass" data-fl="demo">
                <div className="fl-glass-head">
                  <span>Large cap · ranked by 3Y return</span>
                  <em>Illustrative</em>
                </div>
                {SCREEN_ROWS.map(([n, r, w, qt], i) => (
                  <div key={n} className="fl-row" data-fl="row">
                    <span className="fl-rank">{i + 1}</span>
                    <span className="fl-row-name">{n}</span>
                    <span className="fl-row-bar">
                      <i style={{ width: `${w * 100}%` }} />
                    </span>
                    <b>{r}</b>
                    <span className={`fl-q-pill fl-q-${qt.toLowerCase()}`}>{qt}</span>
                  </div>
                ))}
              </div>

              <div className="fl-glass" data-fl="demo">
                <div className="fl-msg" data-fl="d-ask">
                  <span className="fl-msg-who">You</span>
                  Compare Midcap Fund A and B with their benchmark
                </div>
                <div className="fl-look" data-fl="d-look">
                  <span className="fl-spin" />
                  Pulling 3 years of NAV history
                </div>
                <div className="fl-found" data-fl="d-found">
                  <svg viewBox="0 0 440 150">
                    {[0.25, 0.5, 0.75].map((t) => (
                      <line key={t} x1="0" x2="440" y1={150 * t} y2={150 * t} className="fl-gridline" />
                    ))}
                    {DEMO_CHART.slice()
                      .reverse()
                      .map((s) => (
                        <path
                          key={s.key}
                          d={s.d}
                          pathLength={1}
                          data-fl="demoline"
                          className={`fl-cline fl-cline-${s.key}`}
                        />
                      ))}
                  </svg>
                  <p>
                    <strong>Fund A</strong> beat the benchmark by 4.3% a year, with lower beta.
                  </p>
                </div>
              </div>

              <div className="fl-glass" data-fl="demo">
                <div className="fl-glass-head">
                  <span>Fund A vs Fund B · look-through</span>
                  <em>Illustrative</em>
                </div>
                <div className="fl-look-through">
                  <div className="fl-venn" data-fl="d-venn">
                    <svg viewBox="0 0 120 76">
                      <circle cx="44" cy="38" r="30" />
                      <circle cx="76" cy="38" r="30" />
                    </svg>
                    <div>
                      <b>38%</b>
                      <small>overlap · 14 stocks</small>
                    </div>
                  </div>
                  <div className="fl-secs">
                    {SECTORS.map(([n, w]) => (
                      <div key={n} className="fl-sec" data-fl="sec" style={{ ["--w" as string]: w }}>
                        <span>{n}</span>
                        <span className="fl-sec-bar">
                          <i />
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>

              <div className="fl-glass" data-fl="demo">
                <div className="fl-glass-head">
                  <span>How it got there</span>
                  <em>Illustrative</em>
                </div>
                <ol className="fl-ticks">
                  {STEPS.map((s) => (
                    <li key={s} data-fl="tick">
                      <svg viewBox="0 0 12 12">
                        <path d="M2.5 6.2 5 8.6l4.5-5" />
                      </svg>
                      {s}
                    </li>
                  ))}
                </ol>
                <div className="fl-files">
                  <span className="fl-file" data-fl="file">
                    <i className="fl-file-xl">XLS</i> compare-midcap.xlsx
                  </span>
                  <span className="fl-file" data-fl="file">
                    <i className="fl-file-png">PNG</i> growth-of-100.png
                  </span>
                </div>
                <div className="fl-toast" data-fl="d-toast">
                  Saved. Open it in Excel, figures and all.
                </div>
              </div>
            </section>
          </div>
        </div>
      </section>

      {/* Placeholder footer: links and copy to be finalised. */}
      <footer className="fl-footer">
        <div className="fl-footer-top">
          <div className="fl-footer-brand">
            <span className="ex-brand">
              <span className="ex-logo" aria-hidden="true">
                <i />
                <i />
                <i />
              </span>
              Fund Analyst
            </span>
            <p>The analyst that does the work: research on Indian mutual funds, with its working shown.</p>
          </div>
          <nav className="fl-footer-cols" aria-label="Footer">
            {FOOTER_COLS.map((col) => (
              <div key={col.title}>
                <h4>{col.title}</h4>
                <ul>
                  {col.links.map(([label, href]) => (
                    <li key={label}>
                      <Link href={href}>{label}</Link>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </nav>
        </div>
        <div className="fl-footer-bottom">
          <span suppressHydrationWarning>© {new Date().getFullYear()} Fund Analyst</span>
          <span>For research and education. Not investment advice.</span>
        </div>
      </footer>
    </div>
  );
}
