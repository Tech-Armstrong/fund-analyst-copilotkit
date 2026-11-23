"""
Category-wide quartile-journey insights: Most Consistent, Most Volatile,
Best and Worst performers — the panels below the Quartile tab's table.

Ported from mf-research-qr-main/engine/calculation_engine.py's
`quartile_journeys()` (E10 — Consistency & Volatility Boxes). Same rule,
same tie-breaks, same "volatile resolved first, consistent drawn from
what's left" ordering, so the two lists stay disjoint by construction.
This module owns ONLY that classification; screener.py owns fetching the
per-fund histories that feed it.
"""

from __future__ import annotations

TOP_HALF = frozenset({1, 2})
BOTTOM_HALF = frozenset({3, 4})

# What "mostly in Q1/Q2" means for the consistent list: two periods in
# three. Low enough that the box is populated in most categories, high
# enough that a fund splitting its time evenly cannot qualify.
CONSISTENT_MIN_TOP_SHARE = 0.60


def quartile_journeys(
    quartile_grids: dict[str, list[int | None]],
    min_periods: int = 6,
    limit: int = 5,
    extremes: int = 3,
) -> dict[str, list[dict]]:
    """
    Classify each fund by the PATH its quartile took, and split the results
    into lists that cannot overlap.

    A CROSSING is a move between the top half (Q1/Q2) and the bottom half
    (Q3/Q4) from one period to the next, in either direction.

      volatile    the funds that cross most often. Ranked by crossings,
                  then by how evenly they split their time between halves.
      consistent  spent at least CONSISTENT_MIN_TOP_SHARE of their periods
                  in the top half, and are NOT in the volatile list.

    VOLATILE IS RESOLVED FIRST, and consistent is drawn from what is left —
    a fund with both qualities goes under volatile. The two lists cannot
    share a fund.

    BEST AND WORST are a separate question — level, not stability — so
    they are share-based ("most of the time") and may overlap the two
    lists above.

    Gaps (unranked periods) are skipped rather than treated as a move.
    """
    scored = []
    for code, history in quartile_grids.items():
        valid = [q for q in history if q is not None]
        if len(valid) < min_periods:
            continue

        top = sum(1 for q in valid if q in TOP_HALF)
        bottom = len(valid) - top
        crossings = sum(
            1
            for a, b in zip(valid, valid[1:])
            if (a in TOP_HALF) != (b in TOP_HALF)
        )
        scored.append(
            {
                "scheme_code": code,
                "history": history,
                "periods": len(valid),
                "avg_quartile": round(sum(valid) / len(valid), 3),
                "pct_q1": round(valid.count(1) / len(valid), 4),
                "top_share": round(top / len(valid), 4),
                "bottom_share": round(bottom / len(valid), 4),
                "crossings": crossings,
                # How evenly the time splits between halves: 0 means it
                # never left one, 0.5 means a dead heat.
                "balance": round(min(top, bottom) / len(valid), 4),
            }
        )

    volatile = sorted(
        (s for s in scored if s["crossings"] >= 1),
        key=lambda s: (-s["crossings"], -s["balance"], s["avg_quartile"]),
    )[:limit]
    claimed = {s["scheme_code"] for s in volatile}

    consistent = sorted(
        (
            s
            for s in scored
            if s["scheme_code"] not in claimed
            and s["top_share"] >= CONSISTENT_MIN_TOP_SHARE
        ),
        key=lambda s: (-s["top_share"], s["avg_quartile"], -s["pct_q1"]),
    )[:limit]

    best = sorted(
        scored,
        key=lambda s: (-s["top_share"], s["avg_quartile"], -s["pct_q1"]),
    )[:extremes]
    worst = sorted(
        scored,
        key=lambda s: (-s["bottom_share"], -s["avg_quartile"]),
    )[:extremes]

    return {"consistent": consistent, "volatile": volatile, "best": best, "worst": worst}
