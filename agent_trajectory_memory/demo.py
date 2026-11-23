"""
Walk-through of trajectory memory for the fund-analyst agent.

Runs offline: tool bodies are stubs with the same names/args as main.py,
invoked through real LangChain tools so the callback hook is exercised.

    python demo.py            # in-memory
    python demo.py --file     # persist to ./trajectory.rl and reopen it
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime

from langchain_core.tools import tool

from langchain_hook import TrajectoryCallback
from trajectory_store import Entity, TrajectoryStore, now_ms

DAY = 24 * 3600 * 1000


def hdr(title: str):
    print(f"\n{'=' * 78}\n{title}\n{'=' * 78}")


def show(rows):
    for r in rows:
        r = dict(r)
        if "ts" in r and isinstance(r["ts"], int):
            r["ts"] = datetime.fromtimestamp(r["ts"] / 1000).strftime("%m-%d %H:%M:%S")
        if "first_ts" in r:
            r.pop("first_ts"); r.pop("last_ts")
        print("  ", json.dumps(r, default=str))
    if not rows:
        print("   (none)")


# --------------------------------------------------------------- stub tools
_holdings_calls = {"n": 0}


@tool
def get_benchmark_data(benchmark: str, period: str) -> str:
    """Benchmark returns for a period."""
    return json.dumps({"benchmark": benchmark, "period": period, "return_pct": 14.2})


@tool
def analyze_fund_holdings(fund_name: str) -> str:
    """Holding periods of a fund's stocks (Neo4j in the real app)."""
    _holdings_calls["n"] += 1
    if _holdings_calls["n"] <= 2:
        raise TimeoutError("Neo4j query exceeded 30s")
    return f"{fund_name}: 62 holdings, median holding period 19 months, top: HDFC Bank, ICICI Bank"


@tool
def mutual_fund_screener(weight_returns_3m: float, weight_alpha_1y: float,
                         weight_beta_1y: float, category: str) -> str:
    """Rank funds in a category by weighted score."""
    return f"Top 3 in {category}: Parag Parikh Flexi Cap, HDFC Flexi Cap Fund, Kotak Flexicap"


def call(t, args, hook, sid):
    try:
        return t.invoke(args, config={"callbacks": [hook], "metadata": {"thread_id": sid}})
    except Exception as e:  # the agent would see this as a tool error
        return f"<error {e}>"


# --------------------------------------------------------------------- main
def main():
    persist = "--file" in sys.argv
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "trajectory.rl") if persist else ":memory:"
    if persist and os.path.exists(path):
        os.remove(path)

    store = TrajectoryStore(path)
    hook = TrajectoryCallback(store)

    # Yesterday's session, backfilled with explicit timestamps (e.g. imported from logs).
    y = now_ms() - DAY
    store.start_session("mon-analyst", user="analyst-1")
    store.record_step("mon-analyst", "get_benchmark_data", {"benchmark": "NIFTY 500 TRI", "period": "1Y"},
                      result='{"benchmark": "NIFTY 500 TRI", "period": "1Y", "return_pct": 14.2}',
                      tokens=30, ts=y, entities=[Entity("Benchmark", "NIFTY 500 TRI")])
    store.record_step("mon-analyst", "analyze_fund_holdings", {"fund_name": "HDFC Flexi Cap Fund"},
                      result="HDFC Flexi Cap Fund: 61 holdings, median holding period 18 months",
                      tokens=220, ts=y + 60_000, entities=[Entity("Fund", "HDFC Flexi Cap Fund")])
    store.record_step("mon-analyst", "execute_graphdb_chain_tool",
                      {"question": "Compare HDFC Flexi Cap Fund vs Parag Parikh Flexi Cap overlap"},
                      result="Overlap 34%", tokens=90, ts=y + 120_000,
                      entities=[Entity("Fund", "HDFC Flexi Cap Fund"), Entity("Fund", "Parag Parikh Flexi Cap")])

    # Today's live session, recorded automatically by the LangChain hook.
    sid = "tue-analyst"
    store.start_session(sid, user="analyst-1")
    resume_point = now_ms()

    # Scenario 4 check happens before this call: would we even need to call it?
    prior = store.find_prior_result("get_benchmark_data", {"benchmark": "NIFTY 500 TRI", "period": "1Y"},
                                    max_age_ms=2 * DAY, exclude_session=sid)
    call(get_benchmark_data, {"benchmark": "NIFTY 500 TRI", "period": "3Y"}, hook, sid)
    for _ in range(3):  # fails, fails, succeeds
        call(analyze_fund_holdings, {"fund_name": "HDFC Flexi Cap Fund"}, hook, sid)
    for _ in range(3):  # agent re-running the same screen it already has
        call(mutual_fund_screener, {"weight_returns_3m": 0.4, "weight_alpha_1y": 0.4,
                                    "weight_beta_1y": 0.2, "category": "Flexi Cap"}, hook, sid)

    hdr("1. Per-turn look-back: text injected into the next LLM call")
    print(store.context_block(sid, n=8))

    hdr("2. Loop detection: same tool + same args repeated in the recent window")
    show(store.detect_loop(sid, window=8, threshold=3))

    hdr("3. Failure recall: what failed, and did a retry of the same call recover?")
    show(store.failures(sid))

    hdr("4. Cross-session result reuse: 'NIFTY 500 TRI / 1Y' already fetched yesterday?")
    if prior:
        show([prior])
        print("   -> skip the tool call and answer from this result")
    else:
        print("   no -> must call the tool")

    hdr("5. Entity memory: everything any session did about 'HDFC Flexi Cap Fund'")
    show(store.entity_history("Fund", "HDFC Flexi Cap Fund"))

    hdr("6. Graph hop: entities analysed together with 'HDFC Flexi Cap Fund'")
    show(store.related_entities("Fund", "HDFC Flexi Cap Fund"))

    hdr("7. Token / step budget per session (reads relationships only)")
    show(store.budget())

    hdr("8. Resume after a disconnect: steps since the client last synced")
    show(store.steps_since(sid, resume_point - 1))

    hdr("9. Backfill: a late-arriving step with an older ts sorts into place")
    store.record_step(sid, "get_benchmark_data", {"benchmark": "NIFTY 50", "period": "1Y"},
                      result="12.1%", ts=resume_point - 5_000)
    show([{k: r[k] for k in ("seq", "ts", "tool")} for r in store.latest_steps(sid, n=20)][-3:])
    print("   ^ seq 8 (inserted last) is the oldest by ts, so it is last in newest-first order")

    hdr("10. Newest steps across all sessions")
    show(store.recent_across_sessions(5))

    store.close()

    if persist:
        hdr("11. Persistence: reopen trajectory.rl in a new store")
        with TrajectoryStore(path) as again:
            show(again.budget())


if __name__ == "__main__":
    main()
