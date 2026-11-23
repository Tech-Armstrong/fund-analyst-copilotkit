"""
Direct MCP tool access for the Screener page.

The deep agent reaches these same tools through the LLM; the Screener needs
them raw — deterministic columns, no token cost, no 40-second turn. So this
module holds its own cached `MultiServerMCPClient` tool map and calls the
tools directly, reusing the OAuth token cache that `mcp_oauth` already
maintains on disk.

Tool payloads arrive as a list of content blocks whose `text` is a JSON
string; `_unwrap` normalizes that into a dict.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import navstore
import scorecard
from main import DEFAULT_ASSET_CLASS, build_mcp_client
from quartile_insights import quartile_journeys

# Tool maps are cached PER ASSET CLASS, not once per process. The mutual-fund
# and SIF servers share several tool names over entirely different universes,
# so a single global map would let a request for one asset class be answered
# by the other's server.
_tools_by_asset: dict[str, dict[str, Any]] = {}
_tools_lock = asyncio.Lock()


async def _get_tools(asset_class: str = DEFAULT_ASSET_CLASS) -> dict[str, Any]:
    """Discover and cache one asset class's MCP tool map."""
    cached = _tools_by_asset.get(asset_class)
    if cached is not None:
        return cached
    async with _tools_lock:
        if asset_class not in _tools_by_asset:
            client = build_mcp_client(asset_class)
            _tools_by_asset[asset_class] = {
                t.name: t for t in await client.get_tools()
            }
    return _tools_by_asset[asset_class]


async def tool_names(asset_class: str = DEFAULT_ASSET_CLASS) -> set[str]:
    """The tool names this asset class's server exposes — drives /capabilities."""
    return set(await _get_tools(asset_class))


def _unwrap(raw: Any) -> dict:
    """Normalize an MCP tool result into a dict."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, list) and raw:
        block = raw[0]
        text = block.get("text") if isinstance(block, dict) else getattr(block, "text", None)
        if text:
            return json.loads(text)
    if isinstance(raw, str):
        return json.loads(raw)
    return {}


async def _call(
    name: str, args: dict | None = None, asset_class: str = DEFAULT_ASSET_CLASS
) -> dict:
    tools = await _get_tools(asset_class)
    tool = tools.get(name)
    if tool is None:
        # Names the asset class: the SIF server is a strict subset of the MF
        # server today, so "not available" is usually "not on THIS server"
        # rather than a misconfiguration.
        msg = (
            f"MCP tool {name!r} is not available on the {asset_class!r} "
            f"server."
        )
        raise RuntimeError(msg)
    return _unwrap(await tool.ainvoke(args or {}))


async def list_categories(asset_class: str = DEFAULT_ASSET_CLASS) -> list[str]:
    """Category names as the server spells them (uppercase, no 'Fund' suffix)."""
    return (
        await _call("list_categories", asset_class=asset_class)
    ).get("categories", [])


async def category_returns(
    category: str, period: str, asset_class: str = DEFAULT_ASSET_CLASS
) -> dict:
    """Ranked returns for every fund in a category over a named period."""
    return await _call(
        "get_category_returns",
        {"category": category, "period": period},
        asset_class=asset_class,
    )


async def category_risk(category: str, window: str) -> dict:
    """
    Risk metrics for every fund in a category.

    `fund_risk_data` takes scheme codes rather than a category, so the
    category's funds are resolved first and their codes passed through in
    one batched call.
    """
    listing = await _call("list_funds_in_category", {"category": category})
    funds = listing.get("funds", []) or listing.get("results", [])
    codes = [str(f["scheme_code"]) for f in funds if f.get("scheme_code")]
    if not codes:
        return {"window": window, "count": 0, "results": [], "error": listing.get("error")}

    risk = await _call("fund_risk_data", {"scheme_codes": codes, "window": window})

    # fund_risk_data echoes scheme_name for known codes but not fund_house,
    # so fold the listing's names back in for rows that came back bare.
    names = {str(f["scheme_code"]): f for f in funds if f.get("scheme_code")}
    for row in risk.get("results", []):
        meta = names.get(str(row.get("scheme_code")), {})
        row.setdefault("scheme_name", meta.get("scheme_name"))
        row["fund_house"] = meta.get("fund_house")
    return risk


async def category_quartile(category: str, year: int, month: int | None = None,
                            quarter: int | None = None) -> dict:
    """
    Quartile ranking for every fund in a category over ONE CALENDAR period —
    a month, a quarter, or (with neither given) the full year.
    """
    args: dict = {"category": category, "year": year}
    if month is not None:
        args["month"] = month
    if quarter is not None:
        args["quarter"] = quarter
    return await _call("get_quartile_ranking", args)


async def fund_quartile_journey(
    scheme_code: str, cadence: str = "quarter", periods: int = 12
) -> dict:
    """One fund's quartile-rank history — the Quartile tab's per-fund chart."""
    return await _call(
        "get_fund_quartile_journey",
        {"scheme_code": scheme_code, "cadence": cadence, "periods": periods},
    )


async def search_funds(
    query: str, limit: int = 10, asset_class: str = DEFAULT_ASSET_CLASS
) -> list[dict]:
    """
    Fund name search — backs the Quartile tab's custom-basket picker.

    Returns the raw candidate rows (scheme_code, scheme_name, fund_house,
    category, score); the caller decides how many to show.
    """
    if not query.strip():
        return []
    payload = await _call(
        "search_funds", {"query": query}, asset_class=asset_class
    )
    return (payload.get("candidates") or [])[:limit]


# A basket is fetched one fund at a time, so it needs a ceiling: each entry
# is a separate upstream call, and an unbounded list would let one request
# fan out arbitrarily wide. 15 is the UI's cap too — enforced here as well,
# since the endpoint is reachable independently of the UI.
CUSTOM_BASKET_MAX = 15


async def custom_basket_quartiles(
    scheme_codes: list[str], cadence: str = "quarter", periods: int = 13
) -> dict:
    """
    Quartile history for a hand-picked set of funds, which may span
    categories — the Quartile tab's Custom mode.

    Each fund's quartile is the one it ALREADY HOLDS WITHIN ITS OWN
    CATEGORY, straight from get_fund_quartile_journey. Nothing is re-ranked
    against the basket: ten funds a person picked are not a peer group, and
    re-ranking would make this table disagree with the category view for the
    same fund. The per-row `category` is returned so the UI can show which
    peer group each Q refers to.

    Shaped to match category_quartile_insights' `period_labels` + `all_funds`
    so the same table component renders both.
    """
    codes = [c for c in dict.fromkeys(scheme_codes) if c][:CUSTOM_BASKET_MAX]
    if not codes:
        return {"period_labels": [], "all_funds": [], "cadence": cadence,
                "periods": periods, "count": 0}

    # Local store first — the same short-circuit the category view uses. It
    # holds every synced fund's NAVs and ranks them within their own
    # category in milliseconds, versus ~45 SECONDS PER FUND upstream, where
    # the remote server recomputes a whole category's journey to answer for
    # one fund. This is the difference between a basket that loads instantly
    # and one that takes a minute and a half for four funds.
    local = await asyncio.to_thread(navstore.funds_periods, codes, cadence, periods)
    if local and local["all_funds"]:
        served = {f["scheme_code"] for f in local["all_funds"]}
        missing = [c for c in codes if c not in served]
        if not missing:
            return {"cadence": cadence, "periods": periods,
                    "period_labels": local["period_labels"],
                    "all_funds": local["all_funds"],
                    "count": len(local["all_funds"]), "source": "local"}
        # Partially covered: fall through so the funds the store has never
        # synced still come back, rather than silently vanishing.

    # Per-fund cache, keyed the same way the category cache is. Adding a
    # fund to a basket re-requests the whole basket, so without this every
    # addition would re-pay the upstream cost for funds already fetched.
    now = time.monotonic()
    fresh: dict[str, dict] = {}
    stale: list[str] = []
    for c in codes:
        hit = _journey_cache.get(f"{c}|{cadence}|{periods}")
        if hit and (now - hit[0]) < _INSIGHTS_TTL_SECONDS:
            fresh[c] = hit[1]
        else:
            stale.append(c)

    # Fanned out rather than sequential: 15 funds one after another would be
    # 15 round trips of latency for data that has no ordering dependency.
    fetched = await asyncio.gather(
        *(fund_quartile_journey(c, cadence, periods) for c in stale),
        return_exceptions=True,
    )
    for c, j in zip(stale, fetched):
        if isinstance(j, dict) and not j.get("error"):
            _journey_cache[f"{c}|{cadence}|{periods}"] = (now, j)
        fresh[c] = j
    journeys = [fresh[c] for c in codes]

    # Funds can differ in how far back they go, so the column set is the
    # union of every fund's periods, sorted. Calendar labels ("2026-Q3",
    # "2026-09", "2026") all sort chronologically as plain strings.
    labels: set[str] = set()
    for j in journeys:
        if isinstance(j, dict):
            labels.update(p["period"] for p in j.get("points") or [] if p.get("period"))
    period_labels = sorted(labels)
    index = {label: i for i, label in enumerate(period_labels)}
    width = len(period_labels)

    all_funds: list[dict] = []
    for code, j in zip(codes, journeys):
        if isinstance(j, BaseException):
            all_funds.append({"scheme_code": code, "scheme_name": code,
                              "fund_house": None, "category": None,
                              "history": [None] * width, "returns": [None] * width,
                              "rank": None, "quartile": None, "return_pct": None,
                              "error": str(j)})
            continue

        history: list[int | None] = [None] * width
        returns: list[float | None] = [None] * width
        latest: dict = {}
        for point in j.get("points") or []:
            slot = index.get(point.get("period"))
            if slot is None:
                continue
            history[slot] = point.get("quartile")
            returns[slot] = point.get("return_pct")
            latest = point  # points arrive oldest->newest, so this ends latest

        all_funds.append({
            "scheme_code": code,
            "scheme_name": j.get("scheme_name") or code,
            "fund_house": j.get("fund_house"),
            "category": j.get("category"),
            "history": history,
            "returns": returns,
            # The latest period's figures, matching what the category view
            # puts in these fields — they are what the table sorts on.
            "rank": latest.get("rank"),
            "quartile": latest.get("quartile"),
            "return_pct": latest.get("return_pct"),
            "peer_count": latest.get("peer_count"),
            "error": j.get("error"),
        })

    # Same ordering rule as the category view: best current rank first, funds
    # with no current rank last.
    all_funds.sort(key=lambda f: (f["rank"] is None, f["rank"] or 0))
    return {"cadence": cadence, "periods": periods,
            "period_labels": period_labels, "all_funds": all_funds,
            "count": len(all_funds)}


# The Quartile tab reads from the LOCAL DuckDB store (navstore) whenever the
# background warmer has that category's NAVs — ~37ms instead of ~66s, and
# every cadence/period combination comes off the same rows, so switching
# Monthly/Quarterly/Annual costs nothing.
#
# The remote get_fund_quartile_journey stays as the fallback for a category
# the warmer hasn't reached yet. It costs ~5s PER CALENDAR PERIOD server
# side (13 quarters = ~66s), which is exactly what the store exists to
# avoid, so its result is still cached in-process with a TTL.
_INSIGHTS_TTL_SECONDS = 45 * 60
_insights_cache: dict[str, tuple[float, dict]] = {}
# Per-FUND journeys, for custom baskets. Separate from _insights_cache
# because the key is a scheme code, not a category, and a basket hits it
# one fund at a time.
_journey_cache: dict[str, tuple[float, dict]] = {}

# Consistent/Volatile need a real track record before a fund qualifies —
# same rule as the reference mf-research-qr engine: 6 periods for monthly/
# quarterly, 4 for annual (which rarely has more than ~5).
_MIN_PERIODS = {"year": 4}
_DEFAULT_MIN_PERIODS = 6


async def category_quartile_insights(
    category: str, cadence: str = "quarter", periods: int = 13
) -> dict:
    """
    The Quartile tab's data source: every fund's calendar-period quartile
    history (`all_funds`, driving the table) plus the Most Consistent /
    Most Volatile / Best / Worst panels — all from one upstream call, so
    the table and the panels can never disagree.
    """
    min_periods = _MIN_PERIODS.get(cadence, _DEFAULT_MIN_PERIODS)

    # Local store first — no cache needed, the query is milliseconds.
    local = await asyncio.to_thread(_local_periods, category, cadence, periods)
    if local:
        return _assemble(category, cadence, periods, min_periods,
                         local["period_labels"], local["all_funds"], None)

    cache_key = f"{category}|{cadence}|{periods}"
    cached = _insights_cache.get(cache_key)
    if cached and (time.monotonic() - cached[0]) < _INSIGHTS_TTL_SECONDS:
        return cached[1]

    payload = await _call(
        "get_fund_quartile_journey",
        {"category": category, "cadence": cadence, "periods": periods},
    )
    funds: dict[str, dict] = payload.get("funds") or {}

    # Period labels are calendar strings shared by construction, so the
    # union is just the sorted distinct set — chronological for every
    # cadence ("2026-Q3", "2026-09", "2026" all sort correctly).
    period_labels = sorted({
        p["period"]
        for f in funds.values()
        for p in (f.get("points") or [])
        if p.get("period")
    })
    index = {label: i for i, label in enumerate(period_labels)}
    n = len(period_labels)

    all_funds: list[dict] = []
    for code, fund in funds.items():
        code = str(code)
        history: list[int | None] = [None] * n
        returns: list[float | None] = [None] * n
        # A fund only has points for periods it existed in, so slot each
        # one by its label — index i is the same period for every fund.
        for p in fund.get("points") or []:
            i = index.get(p.get("period"))
            if i is not None:
                history[i] = p.get("quartile")
                returns[i] = p.get("return_pct")
        latest = (fund.get("points") or [{}])[-1]
        all_funds.append(
            {
                "scheme_code": code,
                "scheme_name": fund.get("scheme_name") or code,
                "fund_house": fund.get("fund_house"),
                "history": history,
                "returns": returns,
                "rank": latest.get("rank"),
                "quartile": latest.get("quartile"),
                "return_pct": latest.get("return_pct"),
                "error": fund.get("error"),
            }
        )
    # Best rank (lowest number) first; funds with no current rank sort last.
    all_funds.sort(key=lambda f: f["rank"] if f["rank"] is not None else float("inf"))

    result = _assemble(category, cadence, periods, min_periods,
                       period_labels, all_funds, payload.get("error"))
    _insights_cache[cache_key] = (time.monotonic(), result)
    return result


def _local_periods(category: str, cadence: str, periods: int) -> dict | None:
    """navstore's rows for this category, or None if it hasn't been warmed."""
    try:
        local = navstore.category_periods(category, cadence, periods)
    except Exception:  # noqa: BLE001 - a store problem must not break the page
        return None
    return local if local["all_funds"] else None


def _assemble(category, cadence, periods, min_periods, period_labels,
              all_funds, error) -> dict:
    """
    Wrap a set of per-fund rows in the insight panels. Shared by both
    sources so the local and remote paths return an identical shape.
    """
    names = {f["scheme_code"]: f["scheme_name"] for f in all_funds}
    grids = {f["scheme_code"]: f["history"] for f in all_funds}
    classified = quartile_journeys(grids, min_periods=min_periods)

    def _enrich(entries: list[dict]) -> list[dict]:
        for e in entries:
            e["scheme_name"] = names.get(e["scheme_code"], e["scheme_code"])
        return entries

    return {
        "category": category,
        "cadence": cadence,
        "periods": periods,
        "min_periods": min_periods,
        "period_labels": period_labels,
        "all_funds": all_funds,
        "consistent": _enrich(classified["consistent"]),
        "volatile": _enrich(classified["volatile"]),
        "best": _enrich(classified["best"]),
        "worst": _enrich(classified["worst"]),
        "error": error,
    }


# Scorecard raw data — risk + returns for the whole category plus the
# benchmark's own risk/returns, which is all the weighted model needs.
#
# Unlike the quartile insights this is only ~5 batched calls (~10s) rather
# than one call per fund, because fund_risk_data and get_category_returns
# both take the whole category at once. It is still cached, for two
# reasons: the weights are editable in the UI, and re-scoring on a weight
# change must NOT re-fetch — scoring is pure maths over this payload, so
# dragging a slider should be instant.
_SCORECARD_TTL_SECONDS = 45 * 60
_scorecard_cache: dict[str, tuple[float, dict]] = {}


async def category_scorecard_data(category: str, window: str = "3Y") -> dict:
    """
    Everything the weighted scorecard scores, for one category.

    Returns the merged per-fund metric rows (unscored — scoring happens per
    request since weights are user-editable) plus the benchmark context used
    to derive Relative Risk / Relative Return / Alpha.
    """
    cache_key = f"{category}|{window}"
    cached = _scorecard_cache.get(cache_key)
    if cached and (time.monotonic() - cached[0]) < _SCORECARD_TTL_SECONDS:
        return cached[1]

    risk = await category_risk(category, window)
    risk_rows = [r for r in risk.get("results", []) if not r.get("error")]
    if not risk_rows:
        result = {
            "category": category,
            "window": window,
            "funds": [],
            "error": risk.get("error") or "No risk data for this category.",
        }
        _scorecard_cache[cache_key] = (time.monotonic(), result)
        return result

    # Every fund in a category shares one category-default benchmark, so the
    # first non-null ticker is the category's benchmark for relative metrics.
    bench_ticker = next(
        (r.get("benchmark_ticker") for r in risk_rows if r.get("benchmark_ticker")), None
    )

    returns = await category_returns(category, window)
    return_rows = [r for r in returns.get("results", []) if not r.get("error")]

    bench_std_dev = bench_cagr = bench_return = None
    bench_name = None
    if bench_ticker:
        b_risk = await index_risk([bench_ticker], window)
        b_rows = b_risk.get("results", [])
        if b_rows:
            bench_std_dev = b_rows[0].get("std_dev_pct")
            bench_name = b_rows[0].get("index_name")
        b_ret = await index_returns([bench_ticker], window)
        b_ret_rows = b_ret.get("results", [])
        if b_ret_rows:
            bench_cagr = b_ret_rows[0].get("cagr_pct")
            bench_return = b_ret_rows[0].get("return_pct")
            if bench_cagr is None:
                bench_cagr = bench_return
            bench_name = bench_name or b_ret_rows[0].get("index_name")

    funds = scorecard.build_fund_metrics(
        risk_rows,
        return_rows,
        bench_std_dev,
        bench_cagr,
        bench_return,
        risk.get("risk_free_rate_pct"),
    )

    result = {
        "category": category,
        "window": window,
        "as_of": risk.get("as_of"),
        "risk_free_rate_pct": risk.get("risk_free_rate_pct"),
        "benchmark_ticker": bench_ticker,
        "benchmark_name": bench_name,
        "benchmark_std_dev_pct": bench_std_dev,
        "benchmark_cagr_pct": bench_cagr,
        "benchmark_return_pct": bench_return,
        "funds": funds,
    }
    _scorecard_cache[cache_key] = (time.monotonic(), result)
    return result


async def list_indices() -> list[dict]:
    """Benchmark indices available to compare funds against."""
    return (await _call("list_indices")).get("indices", [])


async def index_returns(tickers: list[str], period: str) -> dict:
    """Returns for one or more benchmark indices over a named period."""
    if not tickers:
        return {"results": []}
    return await _call("get_index_returns", {"tickers": tickers, "period": period})


async def index_risk(tickers: list[str], window: str) -> dict:
    """
    Risk metrics for benchmark indices.

    Only std_dev_pct and sharpe_ratio come back — beta, max drawdown and
    Calmar are fund-vs-benchmark measures that do not apply to the
    benchmark itself, so those columns stay empty for index rows.
    """
    if not tickers:
        return {"results": []}
    return await _call("index_risk_data", {"tickers": tickers, "window": window})


async def data_status() -> dict:
    """Freshness of the NAV/index snapshot behind every other tool."""
    return await _call("data_status")
