"""
Weighted multi-factor fund scorecard — the Screener's "Scorecard" tab.

Ported from the "Dashboard (All Categories).xlsx" model: every fund in a
category is scored on a set of weighted parameters grouped into Risk
Ratios / Performance Ratios / Drawdown, then ranked to produce the
dashboard's Top-10 list.

TWO PARAMETERS FROM THE SHEET ARE NOT IMPLEMENTED, deliberately:

  Recovery Time   needs a daily NAV walk (peak -> trough -> recovery) per
                  fund, which the MCP surface only supports one fund at a
                  time — it would turn a 5-call screen into a 5+N-call one.
  % Active Share  needs the benchmark index's constituent weights to diff
                  the fund's holdings against. No MCP tool exposes index
                  constituents, so it cannot be derived at all today.

Rather than show them as permanently blank columns, they are dropped and
the remaining weights are RENORMALIZED to sum to 1.0 (see
`normalize_weights`). The API reports which parameters were dropped and
what the renormalization factor was, so the UI can say so rather than
silently presenting a different model than the spreadsheet.

Scoring is percentile-based within the category, like the reference
engine's composite_risk_score: each parameter is ranked across the
eligible funds and converted to a 0-100 percentile, so parameters with
wildly different units (a beta of 0.9 vs a std dev of 14.1%) combine
sensibly. `HIGHER_IS_BETTER` records which direction is good for each.
"""

from __future__ import annotations

from typing import Any, Optional

# ── Parameter catalogue ──────────────────────────────────────────────────
#
# key            -> the field this scores, resolved in build_fund_metrics()
# label          -> what the UI shows
# group          -> risk | performance | drawdown (the sheet's three blocks)
# higher_better  -> direction of "good"; drives the percentile flip
#
# Order matters only for display.
PARAMETERS: list[dict[str, Any]] = [
    # Risk Ratios
    {"key": "beta", "label": "Beta", "group": "risk", "higher_better": False},
    {"key": "relative_risk", "label": "Relative Risk", "group": "risk", "higher_better": False},
    {"key": "sortino_ratio", "label": "Sortino", "group": "risk", "higher_better": True},
    {"key": "downside_capture_pct", "label": "Down Capture Ratio", "group": "risk", "higher_better": False},
    {"key": "std_dev_pct", "label": "Standard Deviation", "group": "risk", "higher_better": False},
    # Performance Ratios
    {"key": "return_pct", "label": "Returns", "group": "performance", "higher_better": True},
    {"key": "relative_return_pct", "label": "Relative Return (%)", "group": "performance", "higher_better": True},
    {"key": "alpha", "label": "Alpha", "group": "performance", "higher_better": True},
    {"key": "upside_capture_pct", "label": "Up Capture Ratio", "group": "performance", "higher_better": True},
    # Drawdown
    {"key": "max_drawdown_pct", "label": "Max Drawdown", "group": "drawdown", "higher_better": False},
]

_PARAM_BY_KEY = {p["key"]: p for p in PARAMETERS}

GROUPS = [
    {"key": "risk", "label": "Risk Ratios"},
    {"key": "performance", "label": "Performance Ratios"},
    {"key": "drawdown", "label": "Drawdown"},
]

# Parameters the spreadsheet weights but we cannot compute — surfaced to
# the UI so the omission is visible rather than silent. See module docstring.
DROPPED_PARAMETERS = [
    {
        "label": "Recovery Time",
        "sheet_weight": 0.06,
        "reason": "Needs a daily NAV peak/trough/recovery walk per fund — one extra MCP call per fund.",
    },
    {
        "label": "% Active Share",
        "sheet_weight": 0.08,
        "reason": "Needs benchmark index constituent weights, which no MCP tool exposes.",
    },
]

# Per-category default weights, transcribed from the workbook's per-category
# blocks. Large Cap runs 0.5/0.3/0.2 without Sortino; Mid Cap runs 0.4/0.4/0.2
# WITH Sortino; Large & Mid runs 0.4/0.4/0.2 without. Anything not listed
# falls back to DEFAULT_WEIGHTS. These are the sheet's pre-renormalization
# numbers — normalize_weights() rescales whatever survives to sum to 1.
_LARGE_CAP_WEIGHTS = {
    "beta": 0.10,
    "relative_risk": 0.20,
    "sortino_ratio": 0.0,
    "downside_capture_pct": 0.10,
    "std_dev_pct": 0.10,
    "return_pct": 0.0,
    "relative_return_pct": 0.10,
    "alpha": 0.10,
    "upside_capture_pct": 0.10,
    "max_drawdown_pct": 0.06,
}
_MID_CAP_WEIGHTS = {
    "beta": 0.08,
    "relative_risk": 0.08,
    "sortino_ratio": 0.08,
    "downside_capture_pct": 0.08,
    "std_dev_pct": 0.08,
    "return_pct": 0.10,
    "relative_return_pct": 0.10,
    "alpha": 0.10,
    "upside_capture_pct": 0.10,
    "max_drawdown_pct": 0.06,
}
_LARGE_AND_MID_WEIGHTS = {
    "beta": 0.10,
    "relative_risk": 0.10,
    "sortino_ratio": 0.0,
    "downside_capture_pct": 0.10,
    "std_dev_pct": 0.10,
    "return_pct": 0.0,
    "relative_return_pct": 0.10,
    "alpha": 0.10,
    "upside_capture_pct": 0.10,
    "max_drawdown_pct": 0.06,
}

DEFAULT_WEIGHTS = _MID_CAP_WEIGHTS

CATEGORY_WEIGHTS: dict[str, dict[str, float]] = {
    "LARGE CAP": _LARGE_CAP_WEIGHTS,
    "MID CAP": _MID_CAP_WEIGHTS,
    "LARGE & MID CAP": _LARGE_AND_MID_WEIGHTS,
}


def default_weights_for(category: str) -> dict[str, float]:
    """The sheet's weights for this category, or the Mid Cap shape as a base."""
    return dict(CATEGORY_WEIGHTS.get(category.strip().upper(), DEFAULT_WEIGHTS))


def normalize_weights(weights: dict[str, float]) -> tuple[dict[str, float], float]:
    """
    Rescale weights to sum to 1.0, dropping unknown keys and non-positives.

    Returns (normalized, raw_total). raw_total is what the caller passed in
    and is echoed to the UI so it can show "your 0.86 was scaled to 1.00" —
    the whole point of renormalizing after dropping Recovery Time and
    % Active Share is that it should be visible, not silent.
    """
    clean = {
        k: float(v)
        for k, v in weights.items()
        if k in _PARAM_BY_KEY and isinstance(v, (int, float)) and float(v) > 0
    }
    total = sum(clean.values())
    if total <= 0:
        return {}, 0.0
    return {k: v / total for k, v in clean.items()}, total


def _percentile_scores(
    values: list[Optional[float]], higher_better: bool
) -> list[Optional[float]]:
    """
    Rank eligible values within the category and map to a 0-100 percentile,
    best = 100. Funds with no value score None and are excluded from the
    ranking entirely rather than being treated as zero — a missing beta is
    "unknown", not "worst possible".

    Ties share the best rank of the tied run, so two identical betas cannot
    be separated by list order.
    """
    eligible = [(i, v) for i, v in enumerate(values) if v is not None]
    n = len(eligible)
    out: list[Optional[float]] = [None] * len(values)
    if n == 0:
        return out
    if n == 1:
        out[eligible[0][0]] = 100.0
        return out

    ordered = sorted(eligible, key=lambda iv: iv[1], reverse=higher_better)
    rank_of: dict[int, int] = {}
    prev_val = None
    prev_rank = 0
    for pos, (idx, val) in enumerate(ordered):
        if prev_val is not None and val == prev_val:
            rank_of[idx] = prev_rank
        else:
            rank_of[idx] = pos
            prev_rank = pos
            prev_val = val
    for idx, rank in rank_of.items():
        out[idx] = round((1 - rank / (n - 1)) * 100, 2)
    return out


def build_fund_metrics(
    risk_rows: list[dict],
    return_rows: list[dict],
    bench_std_dev: Optional[float],
    bench_cagr_pct: Optional[float],
    bench_return_pct: Optional[float],
    risk_free_rate_pct: Optional[float],
) -> list[dict]:
    """
    Join the risk and returns payloads into one row per fund carrying every
    scoreable parameter, deriving the three the MCP server does not return
    directly:

      relative_risk        fund std dev / benchmark std dev  (1.0 = same
                           volatility as the benchmark; < 1 is calmer)
      relative_return_pct  fund return - benchmark return, in points
      alpha                CAGR - (Rf + beta * (bench CAGR - Rf)), the
                           CAPM residual: return earned beyond what the
                           fund's beta alone would predict.

    Alpha needs the fund's own CAGR, which fund_risk_data computes
    internally but deliberately does not return (get_fund_returns is the
    single source of truth for returns), so it is taken from the returns
    payload and matched by scheme_code.
    """
    returns_by_code = {str(r.get("scheme_code")): r for r in return_rows}

    merged: list[dict] = []
    for row in risk_rows:
        code = str(row.get("scheme_code"))
        ret = returns_by_code.get(code, {})

        std_dev = row.get("std_dev_pct")
        beta = row.get("beta")
        # cagr_pct is only populated for windows longer than a year; for
        # shorter ones return_pct IS the period return, so fall back to it
        # rather than dropping alpha entirely.
        fund_cagr = ret.get("cagr_pct")
        if fund_cagr is None:
            fund_cagr = ret.get("return_pct")
        fund_return = ret.get("return_pct")

        relative_risk = (
            std_dev / bench_std_dev
            if std_dev is not None and bench_std_dev not in (None, 0)
            else None
        )
        relative_return = (
            fund_return - bench_return_pct
            if fund_return is not None and bench_return_pct is not None
            else None
        )
        alpha = None
        if (
            fund_cagr is not None
            and beta is not None
            and bench_cagr_pct is not None
            and risk_free_rate_pct is not None
        ):
            expected = risk_free_rate_pct + beta * (bench_cagr_pct - risk_free_rate_pct)
            alpha = round(fund_cagr - expected, 4)

        merged.append(
            {
                "scheme_code": code,
                "scheme_name": row.get("scheme_name") or ret.get("scheme_name") or code,
                "fund_house": row.get("fund_house") or ret.get("fund_house"),
                # scoreable parameters
                "beta": beta,
                "relative_risk": round(relative_risk, 4) if relative_risk is not None else None,
                "sortino_ratio": row.get("sortino_ratio"),
                "downside_capture_pct": row.get("downside_capture_pct"),
                "std_dev_pct": std_dev,
                "return_pct": fund_return,
                "relative_return_pct": round(relative_return, 4) if relative_return is not None else None,
                "alpha": alpha,
                "upside_capture_pct": row.get("upside_capture_pct"),
                "max_drawdown_pct": row.get("max_drawdown_pct"),
                # context, not scored
                "sharpe_ratio": row.get("sharpe_ratio"),
                "cagr_pct": ret.get("cagr_pct"),
                "benchmark_ticker": row.get("benchmark_ticker"),
            }
        )
    return merged


def score_funds(funds: list[dict], weights: dict[str, float]) -> list[dict]:
    """
    Percentile-score every fund on each weighted parameter, combine into a
    0-100 composite, and rank. Returns a new list sorted best-first.

    A fund missing some parameter is scored on the ones it HAS, with its
    composite divided by the weight actually applied — otherwise a fund
    with no beta would be pushed down purely for having a gap in its data.
    `coverage` reports how much of the weight it could be scored on, so the
    UI can flag a fund scored on only part of the model.
    """
    normalized, raw_total = normalize_weights(weights)
    if not funds or not normalized:
        return []

    # Percentile each parameter across the whole category at once.
    param_scores: dict[str, list[Optional[float]]] = {}
    for key in normalized:
        param = _PARAM_BY_KEY[key]
        param_scores[key] = _percentile_scores(
            [f.get(key) for f in funds], param["higher_better"]
        )

    scored: list[dict] = []
    for i, fund in enumerate(funds):
        contributions: dict[str, dict[str, Any]] = {}
        group_totals: dict[str, float] = {g["key"]: 0.0 for g in GROUPS}
        group_weights: dict[str, float] = {g["key"]: 0.0 for g in GROUPS}
        weighted_sum = 0.0
        applied_weight = 0.0

        for key, w in normalized.items():
            s = param_scores[key][i]
            group = _PARAM_BY_KEY[key]["group"]
            contributions[key] = {
                "value": fund.get(key),
                "score": s,
                "weight": round(w, 6),
                "contribution": round(s * w, 4) if s is not None else None,
            }
            if s is None:
                continue
            weighted_sum += s * w
            applied_weight += w
            group_totals[group] += s * w
            group_weights[group] += w

        composite = round(weighted_sum / applied_weight, 2) if applied_weight > 0 else None
        group_scores = {
            g: round(group_totals[g] / group_weights[g], 2) if group_weights[g] > 0 else None
            for g in group_totals
        }

        scored.append(
            {
                **fund,
                "score": composite,
                "coverage": round(applied_weight, 4),
                "group_scores": group_scores,
                "parameters": contributions,
            }
        )

    scored.sort(key=lambda f: f["score"] if f["score"] is not None else -1.0, reverse=True)
    for i, f in enumerate(scored, start=1):
        f["rank"] = i if f["score"] is not None else None
    return scored
