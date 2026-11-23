"""
Local NAV store — a DuckDB file holding month-end NAVs for every scheme,
plus the quartile maths computed over them in SQL.

Why this exists
---------------
get_fund_quartile_journey costs ~5s PER CALENDAR PERIOD server-side, so a
13-quarter category table took ~66s and every cadence switch paid it again
from scratch. Fund count is nearly free by comparison (1 fund x 13 periods
= 45s, 35 funds x 13 periods = 66s), because the server recomputes the
whole period grid per request.

get_fund_nav_history returns 40 month-end rows for a 3-year span in ~2s,
and month-end NAVs are exactly what calendar-period returns are built
from. So we fetch NAVs once, store them, and compute quartiles locally:
every cadence and period count then comes off the same rows in
milliseconds.

Correctness
-----------
_quartile() mirrors the server's bracket rule exactly - equal brackets of
n//4 with the remainder handed to the BOTTOM quartiles (Q4 first, then Q3,
then Q2), NOT the naive ROUNDUP which promotes spare funds into Q1.
Categories with fewer than 3 ranked funds fall back to ROUNDUP, same as
the source. verify_against_server() spot-checks our output against
get_quartile_ranking so drift shows up as a test failure rather than
silently wrong pills.
"""

from __future__ import annotations

import asyncio
import math
import os
import threading
from typing import Iterable

import duckdb

# Month-end NAVs only: a calendar period's return is close-to-close, so
# daily rows (1062 vs 40 for the same span) buy nothing for this and cost
# ~25x the storage and transfer.
NAV_FREQUENCY = "monthly"
# How far back to seed. Annual mode at 6 periods needs ~7 calendar years
# plus the prior year's close to compute the oldest return.
HISTORY_START = "2018-01-01"

_DB_PATH = os.path.join(os.path.dirname(__file__), "navstore.duckdb")

# DuckDB connections are not thread-safe; FastAPI runs handlers across a
# threadpool, so hand out a cursor per caller off one shared database.
_conn: duckdb.DuckDBPyConnection | None = None
_conn_lock = threading.Lock()


def connect() -> duckdb.DuckDBPyConnection:
    """A thread-local cursor onto the shared store, schema already applied."""
    global _conn
    with _conn_lock:
        if _conn is None:
            _conn = duckdb.connect(_DB_PATH)
            _init_schema(_conn)
    return _conn.cursor()


def _init_schema(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS fund (
            scheme_code  VARCHAR PRIMARY KEY,
            scheme_name  VARCHAR,
            fund_house   VARCHAR,
            category     VARCHAR
        );
        CREATE TABLE IF NOT EXISTS nav (
            scheme_code  VARCHAR,
            nav_date     DATE,
            nav          DOUBLE,
            PRIMARY KEY (scheme_code, nav_date)
        );
        -- One row per scheme, written when its NAV history was last pulled.
        CREATE TABLE IF NOT EXISTS nav_sync (
            scheme_code  VARCHAR PRIMARY KEY,
            synced_at    TIMESTAMP,
            last_nav     DATE
        );
        """
    )


# ── Writes ───────────────────────────────────────────────────────────────


def upsert_funds(rows: Iterable[dict]) -> int:
    """Replace the fund metadata for the given schemes."""
    payload = [
        (
            str(r["scheme_code"]),
            r.get("scheme_name"),
            r.get("fund_house"),
            r.get("category"),
        )
        for r in rows
        if r.get("scheme_code")
    ]
    if not payload:
        return 0
    con = connect()
    con.executemany(
        """
        INSERT INTO fund (scheme_code, scheme_name, fund_house, category)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (scheme_code) DO UPDATE SET
            scheme_name = excluded.scheme_name,
            fund_house  = excluded.fund_house,
            category    = excluded.category
        """,
        payload,
    )
    return len(payload)


def upsert_navs(scheme_code: str, series: Iterable[dict]) -> int:
    """
    Store one fund's NAV series. Idempotent — re-fetching an overlapping
    span updates in place rather than duplicating, so a refresh can safely
    ask for a window that overlaps what we already hold.
    """
    payload = [
        (str(scheme_code), s["nav_date"], float(s["nav"]))
        for s in series
        if s.get("nav_date") and s.get("nav") is not None
    ]
    if not payload:
        return 0
    con = connect()
    con.executemany(
        """
        INSERT INTO nav (scheme_code, nav_date, nav) VALUES (?, ?, ?)
        ON CONFLICT (scheme_code, nav_date) DO UPDATE SET nav = excluded.nav
        """,
        payload,
    )
    con.execute(
        """
        INSERT INTO nav_sync (scheme_code, synced_at, last_nav)
        VALUES (?, now(), (SELECT max(nav_date) FROM nav WHERE scheme_code = ?))
        ON CONFLICT (scheme_code) DO UPDATE SET
            synced_at = excluded.synced_at,
            last_nav  = excluded.last_nav
        """,
        [str(scheme_code), str(scheme_code)],
    )
    return len(payload)


def schemes_needing_sync(codes: Iterable[str], max_age_hours: float = 12.0) -> list[str]:
    """
    Which of `codes` have never been pulled, or were pulled longer ago than
    max_age_hours. The upstream snapshot refreshes every ~4h and month-end
    NAVs only move once a month, so a 12h floor is comfortably fresh.
    """
    codes = [str(c) for c in codes]
    if not codes:
        return []
    con = connect()
    rows = con.execute(
        """
        SELECT c.code FROM (SELECT unnest(?::VARCHAR[]) AS code) c
        LEFT JOIN nav_sync s ON s.scheme_code = c.code
        WHERE s.scheme_code IS NULL
           OR s.synced_at < now() - INTERVAL (?) HOUR
        """,
        [codes, max_age_hours],
    ).fetchall()
    return [r[0] for r in rows]


def coverage() -> dict:
    """Row counts and freshness — what /screener/navstore-status reports."""
    con = connect()
    funds, navs, synced = con.execute(
        """
        SELECT (SELECT count(*) FROM fund),
               (SELECT count(*) FROM nav),
               (SELECT count(*) FROM nav_sync)
        """
    ).fetchone()
    span = con.execute("SELECT min(nav_date), max(nav_date) FROM nav").fetchone()
    last = con.execute("SELECT max(synced_at) FROM nav_sync").fetchone()[0]
    return {
        "funds": funds,
        "nav_rows": navs,
        "schemes_synced": synced,
        "earliest_nav": str(span[0]) if span[0] else None,
        "latest_nav": str(span[1]) if span[1] else None,
        "last_sync_utc": str(last) if last else None,
    }


# ── Quartile maths ───────────────────────────────────────────────────────

# Maps a cadence to the SQL expression that labels a NAV date with the
# calendar period it closes, and to the period's display key.
_PERIOD_SQL = {
    "month": "strftime(nav_date, '%Y-%m')",
    "quarter": "strftime(nav_date, '%Y') || '-Q' || CAST(quarter(nav_date) AS VARCHAR)",
    "year": "strftime(nav_date, '%Y')",
}


def _quartile(rank: int, n: int) -> int:
    """
    The server's bracket rule: equal brackets of n//4, remainder to the
    BOTTOM quartiles (Q4, then Q3, then Q2). Under 3 ranked funds falls
    back to ROUNDUP, matching the source's own small-pool carve-out.
    """
    if n < 3:
        return min(4, max(1, math.ceil(rank / (n / 4))))
    base, rem = n // 4, n - (n // 4) * 4
    sizes = [base, base, base, base]
    for q in (3, 2, 1):  # Q4, then Q3, then Q2
        if rem <= 0:
            break
        sizes[q] += 1
        rem -= 1
    edge = 0
    for i, size in enumerate(sizes):
        edge += size
        if rank <= edge:
            return i + 1
    return 4


def category_periods(category: str, cadence: str, periods: int) -> dict:
    """
    Every fund in `category` ranked for each of the last `periods` calendar
    periods, computed from the stored NAVs.

    A period's return is close-to-close: the period's own last month-end
    NAV against the PREVIOUS period's last month-end NAV, matching
    get_quartile_ranking's convention (September starts at 31 August's
    NAV, Q3 at 30 June's, a year at the prior 31 December's).
    """
    if cadence not in _PERIOD_SQL:
        msg = f"unknown cadence {cadence!r}"
        raise ValueError(msg)
    period_expr = _PERIOD_SQL[cadence]
    con = connect()

    # Per fund per period: the closing NAV, and the previous period's close
    # via LAG. Returns need consecutive periods, so LAG over the fund's own
    # ordered period list is exactly right — a gap yields a NULL return
    # rather than silently spanning it.
    rows = con.execute(
        f"""
        WITH closes AS (
            SELECT n.scheme_code,
                   {period_expr} AS period,
                   max(n.nav_date) AS close_date,
                   arg_max(n.nav, n.nav_date) AS close_nav
            FROM nav n
            JOIN fund f ON f.scheme_code = n.scheme_code
            WHERE f.category = ?
            GROUP BY 1, 2
        ),
        with_prev AS (
            SELECT scheme_code, period, close_nav,
                   lag(close_nav) OVER (PARTITION BY scheme_code ORDER BY period) AS prev_nav
            FROM closes
        ),
        rets AS (
            SELECT scheme_code, period,
                   (close_nav / prev_nav - 1) * 100 AS return_pct
            FROM with_prev
            WHERE prev_nav IS NOT NULL AND prev_nav > 0
        ),
        recent AS (
            SELECT DISTINCT period FROM rets ORDER BY period DESC LIMIT ?
        )
        SELECT r.period, r.scheme_code, r.return_pct,
               rank() OVER (PARTITION BY r.period ORDER BY r.return_pct DESC) AS rnk,
               count(*) OVER (PARTITION BY r.period) AS peers
        FROM rets r
        JOIN recent USING (period)
        ORDER BY r.period, rnk
        """,
        [category, periods],
    ).fetchall()

    meta = {
        str(c): {"scheme_name": n, "fund_house": h}
        for c, n, h in con.execute(
            "SELECT scheme_code, scheme_name, fund_house FROM fund WHERE category = ?",
            [category],
        ).fetchall()
    }

    period_labels = sorted({r[0] for r in rows})
    index = {label: i for i, label in enumerate(period_labels)}
    n_periods = len(period_labels)

    funds: dict[str, dict] = {}
    for period, code, return_pct, rnk, peers in rows:
        code = str(code)
        entry = funds.setdefault(
            code,
            {
                "scheme_code": code,
                "scheme_name": meta.get(code, {}).get("scheme_name") or code,
                "fund_house": meta.get(code, {}).get("fund_house"),
                "history": [None] * n_periods,
                "returns": [None] * n_periods,
                "rank": None,
                "quartile": None,
                "return_pct": None,
            },
        )
        i = index[period]
        entry["history"][i] = _quartile(int(rnk), int(peers))
        entry["returns"][i] = round(float(return_pct), 4)

    # The table sorts on the newest period, same as the old single-period
    # get_quartile_ranking view did.
    if period_labels:
        newest = n_periods - 1
        for entry in funds.values():
            entry["quartile"] = entry["history"][newest]
            entry["return_pct"] = entry["returns"][newest]
        ordered = sorted(
            (e for e in funds.values() if e["returns"][newest] is not None),
            key=lambda e: -e["returns"][newest],
        )
        for i, entry in enumerate(ordered):
            entry["rank"] = i + 1

    all_funds = sorted(
        funds.values(),
        key=lambda e: e["rank"] if e["rank"] is not None else float("inf"),
    )
    return {"period_labels": period_labels, "all_funds": all_funds}


def funds_periods(scheme_codes: list[str], cadence: str, periods: int) -> dict:
    """
    Quartile history for a hand-picked, possibly cross-category set of funds
    — the Quartile tab's Custom basket, served from the local store.

    THE RANKING IS PER CATEGORY, NOT PER BASKET. Each fund is ranked against
    everything in ITS OWN category, exactly as category_periods does, and the
    basket then just selects rows out of that. Ranking within the basket
    would make the same fund show a different quartile here than on the
    category view, which is the one thing this table must not do.

    Returns None if the store holds none of the requested funds, so the
    caller can fall back to the remote path.
    """
    if cadence not in _PERIOD_SQL:
        msg = f"unknown cadence {cadence!r}"
        raise ValueError(msg)
    if not scheme_codes:
        return {"period_labels": [], "all_funds": []}

    period_expr = _PERIOD_SQL[cadence]
    con = connect()
    codes = [str(c) for c in scheme_codes]

    # Which of the requested funds the store actually knows, and what
    # category each belongs to. A fund the store has never synced has to
    # come from the remote path instead.
    placeholders = ",".join("?" * len(codes))
    known = con.execute(
        f"""SELECT scheme_code, scheme_name, fund_house, category
            FROM fund WHERE scheme_code IN ({placeholders})""",
        codes,
    ).fetchall()
    if not known:
        return None

    meta = {str(c): {"scheme_name": n, "fund_house": h, "category": cat}
            for c, n, h, cat in known}
    categories = sorted({m["category"] for m in meta.values() if m["category"]})
    if not categories:
        return None

    # Rank across every fund in the relevant categories — the peer groups —
    # then keep only the basket's rows. `recent` is per category, since
    # categories can differ in how many periods they have data for.
    cat_placeholders = ",".join("?" * len(categories))
    rows = con.execute(
        f"""
        WITH closes AS (
            SELECT n.scheme_code, f.category,
                   {period_expr} AS period,
                   arg_max(n.nav, n.nav_date) AS close_nav
            FROM nav n
            JOIN fund f ON f.scheme_code = n.scheme_code
            WHERE f.category IN ({cat_placeholders})
            GROUP BY 1, 2, 3
        ),
        with_prev AS (
            SELECT scheme_code, category, period, close_nav,
                   lag(close_nav) OVER (
                       PARTITION BY scheme_code ORDER BY period) AS prev_nav
            FROM closes
        ),
        rets AS (
            SELECT scheme_code, category, period,
                   (close_nav / prev_nav - 1) * 100 AS return_pct
            FROM with_prev
            WHERE prev_nav IS NOT NULL AND prev_nav > 0
        ),
        recent AS (
            SELECT category, period,
                   row_number() OVER (
                       PARTITION BY category ORDER BY period DESC) AS age
            FROM (SELECT DISTINCT category, period FROM rets)
        ),
        ranked AS (
            SELECT r.scheme_code, r.category, r.period, r.return_pct,
                   rank() OVER (PARTITION BY r.category, r.period
                                ORDER BY r.return_pct DESC) AS rnk,
                   count(*) OVER (PARTITION BY r.category, r.period) AS peers
            FROM rets r
            JOIN recent rc
              ON rc.category = r.category AND rc.period = r.period
            WHERE rc.age <= ?
        )
        SELECT period, scheme_code, return_pct, rnk, peers
        FROM ranked
        WHERE scheme_code IN ({placeholders})
        ORDER BY period
        """,
        [*categories, periods, *codes],
    ).fetchall()
    if not rows:
        return None

    period_labels = sorted({r[0] for r in rows})
    index = {label: i for i, label in enumerate(period_labels)}
    n_periods = len(period_labels)

    funds: dict[str, dict] = {}
    for period, code, return_pct, rnk, peers in rows:
        code = str(code)
        m = meta.get(code, {})
        entry = funds.setdefault(code, {
            "scheme_code": code,
            "scheme_name": m.get("scheme_name") or code,
            "fund_house": m.get("fund_house"),
            "category": m.get("category"),
            "history": [None] * n_periods,
            "returns": [None] * n_periods,
            "rank": None, "quartile": None,
            "return_pct": None, "peer_count": None,
            "_newest": None,
        })
        i = index[period]
        entry["history"][i] = _quartile(int(rnk), int(peers))
        entry["returns"][i] = round(float(return_pct), 4)
        # Track which slot this fund's newest observation landed in, rather
        # than assuming the last row seen is the newest: categories can end
        # at different periods, so row order alone does not settle it.
        if entry["_newest"] is None or i > entry["_newest"]:
            entry["_newest"] = i
            entry["rank"] = int(rnk)
            entry["quartile"] = entry["history"][i]
            entry["return_pct"] = entry["returns"][i]
            entry["peer_count"] = int(peers)

    for entry in funds.values():
        del entry["_newest"]

    all_funds = sorted(funds.values(),
                       key=lambda e: (e["rank"] is None, e["rank"] or 0))
    return {"period_labels": period_labels, "all_funds": all_funds}


async def verify_against_server(
    call, category: str, year: int, quarter: int
) -> dict:
    """
    Compare our locally computed ranks/quartiles for one calendar quarter
    against get_quartile_ranking's. `call` is screener._call. Returns match
    counts so a drift in the server's rule surfaces loudly.
    """
    local = category_periods(category, "quarter", 40)
    label = f"{year}-Q{quarter}"
    labels = local["period_labels"]
    if label not in labels:
        return {"category": category, "period": label, "error": "period not in local store"}
    i = labels.index(label)
    mine = {
        f["scheme_code"]: (f["history"][i], f["returns"][i])
        for f in local["all_funds"]
    }
    # Our rank column is the newest period's, so re-rank for the target.
    ranked = sorted(
        ((c, r) for c, (_, r) in mine.items() if r is not None),
        key=lambda kv: -kv[1],
    )
    my_rank = {c: n + 1 for n, (c, _) in enumerate(ranked)}

    srv = await call(
        "get_quartile_ranking",
        {"category": category, "year": year, "quarter": quarter},
    )
    compared = q_match = r_match = 0
    mismatches = []
    for row in srv.get("results") or []:
        code = str(row.get("scheme_code"))
        if row.get("quartile") is None or code not in mine:
            continue
        compared += 1
        if mine[code][0] == row["quartile"]:
            q_match += 1
        if my_rank.get(code) == row["rank"]:
            r_match += 1
        else:
            mismatches.append(
                {
                    "scheme_code": code,
                    "local_rank": my_rank.get(code),
                    "server_rank": row["rank"],
                    "local_return": mine[code][1],
                    "server_return": row.get("return_pct"),
                }
            )
    return {
        "category": category,
        "period": label,
        "compared": compared,
        "quartile_match": q_match,
        "rank_match": r_match,
        "mismatches": mismatches[:10],
    }
