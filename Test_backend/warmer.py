"""
Background NAV sync — fills navstore so the Screener never pays a cold
fetch in front of a user.

Runs as one asyncio task started at app startup. It walks the category
list, pulls each scheme's month-end NAVs into DuckDB, then sleeps until
the next cycle. Because navstore computes every cadence and period count
off the same rows, one pass makes Monthly/Quarterly/Annual all instant.

Ordering matters: PRIORITY_CATEGORIES go first so the categories people
actually open are ready within the first minute or two, rather than
whenever the alphabet gets to them.
"""

from __future__ import annotations

import asyncio
import logging
import time

import navstore

log = logging.getLogger("warmer")

# Warmed first, in this order — the large equity categories the Screener
# opens on and that get the most traffic.
PRIORITY_CATEGORIES = [
    "LARGE CAP",
    "MID CAP",
    "SMALL CAP",
    "FLEXI CAP",
    "LARGE & MID CAP",
    "MULTI CAP",
    "VALUE",
    "ELSS",
    "FOCUSED",
    "BALANCED ADVANTAGE",
]

# The remote server handles ~12 concurrent NAV fetches comfortably; higher
# didn't measurably help and risks tripping rate limits.
CONCURRENCY = 12
# Target interval between cycle STARTS (not between end and next start —
# see run()). Month-end NAVs move once a month and the upstream snapshot
# refreshes every ~4h, so hourly is already generous; what actually gates a
# re-fetch is MAX_AGE_HOURS below, which makes most cycles a cheap no-op.
CYCLE_SECONDS = 60 * 60
# Always yield at least this long between passes, even if one overran
# CYCLE_SECONDS, so the loop can never become a hot spin.
MIN_SLEEP_SECONDS = 60
# Re-pull a scheme only if its last sync is older than this.
MAX_AGE_HOURS = 12.0

_state: dict = {
    "running": False,
    "cycle": 0,
    "categories_done": 0,
    "categories_total": 0,
    "schemes_synced": 0,
    "current": None,
    "last_cycle_seconds": None,
    "next_cycle_in_seconds": None,
    "last_error": None,
}


def status() -> dict:
    """Progress for /screener/navstore-status."""
    return {**_state, "store": navstore.coverage()}


async def _sync_category(call, category: str, sem: asyncio.Semaphore) -> int:
    listing = await call("list_funds_in_category", {"category": category})
    funds = listing.get("funds") or listing.get("results") or []
    rows = [
        {
            "scheme_code": str(f["scheme_code"]),
            "scheme_name": f.get("scheme_name"),
            "fund_house": f.get("fund_house"),
            "category": category,
        }
        for f in funds
        if f.get("scheme_code")
    ]
    navstore.upsert_funds(rows)

    stale = navstore.schemes_needing_sync(
        [r["scheme_code"] for r in rows], MAX_AGE_HOURS
    )
    if not stale:
        return 0

    async def one(code: str) -> int:
        async with sem:
            try:
                res = await call(
                    "get_fund_nav_history",
                    {
                        "scheme_code": code,
                        "start_date": navstore.HISTORY_START,
                        "end_date": time.strftime("%Y-%m-%d"),
                        "frequency": navstore.NAV_FREQUENCY,
                    },
                )
            except Exception:  # noqa: BLE001 - one fund must not sink the pass
                log.warning("nav fetch failed for %s", code, exc_info=True)
                return 0
            return navstore.upsert_navs(code, res.get("series") or [])

    written = await asyncio.gather(*[one(c) for c in stale])
    return sum(1 for w in written if w)


async def run(call) -> None:
    """
    The background loop. `call` is screener._call, passed in so this module
    stays free of import cycles.
    """
    _state["running"] = True
    sem = asyncio.Semaphore(CONCURRENCY)
    while True:
        started = time.time()
        _state["cycle"] += 1
        _state["categories_done"] = 0
        _state["schemes_synced"] = 0
        _state["last_error"] = None
        try:
            res = await call("list_categories", {})
            raw = res.get("categories") or res.get("results") or []
            names = [
                c if isinstance(c, str) else (c.get("category") or c.get("name"))
                for c in raw
            ]
            names = [n for n in names if n]
            # Priority first, then everything else in listing order.
            ordered = [c for c in PRIORITY_CATEGORIES if c in names]
            ordered += [c for c in names if c not in set(ordered)]
            _state["categories_total"] = len(ordered)

            for category in ordered:
                _state["current"] = category
                try:
                    _state["schemes_synced"] += await _sync_category(call, category, sem)
                except Exception:  # noqa: BLE001 - keep going through the list
                    log.warning("category sync failed: %s", category, exc_info=True)
                _state["categories_done"] += 1
        except Exception as exc:  # noqa: BLE001 - never let the loop die
            _state["last_error"] = str(exc)
            log.warning("warm cycle failed", exc_info=True)

        _state["current"] = None
        elapsed = time.time() - started
        _state["last_cycle_seconds"] = round(elapsed, 1)
        # Sleep the REMAINDER of the interval, not a fresh full interval, so
        # cycles start on a fixed rate rather than drifting by however long
        # the pass took. A cold pass (~975s for 808 funds) would otherwise
        # push the next start to CYCLE_SECONDS + 975s and keep sliding.
        # Floored at MIN_SLEEP_SECONDS so a pass that overruns the interval
        # still yields rather than spinning straight into the next one.
        delay = max(MIN_SLEEP_SECONDS, CYCLE_SECONDS - elapsed)
        _state["next_cycle_in_seconds"] = round(delay, 1)
        log.info(
            "warm cycle %d done in %.1fs (%d schemes); next in %.0fs",
            _state["cycle"],
            _state["last_cycle_seconds"],
            _state["schemes_synced"],
            delay,
        )
        await asyncio.sleep(delay)
