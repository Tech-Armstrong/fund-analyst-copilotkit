"""
Agent trajectory memory on an embedded graph (relate / RelateDB).

Based on the relate cookbook "agent trajectory timeline":
https://relatedb.ai/cookbook/agent-trajectory-timeline/

Graph shape
-----------
    (:Session {id})-[:STEP {ts, seq, tokens}]->(:Step {...})-[:CALLED]->(:Tool {name})
                                                    |
                                                    +-[:ABOUT]->(:Entity {key, kind, name})
                                                    +-[:RETRY_OF]->(:Step)
                                                    +-[:SPAWNED]->(:Step)  (task -> sub-agent steps)

* ``ts`` is epoch milliseconds stored as an INTEGER on the STEP relationship.
  relate keeps relationships sorted by an integer ``ts``, so "latest N steps"
  stops after N hops instead of scanning the whole session. A datetime or
  string ``ts`` silently breaks that ordering; a constraint rejects it.
* ``tokens`` lives on the relationship so budget queries never load Step nodes.
* ABOUT / RETRY_OF are additions beyond the cookbook. They make the log a graph:
  "everything any session did about fund X" is a single hop from the entity.

Threading
---------
relate connections belong to the thread that opened them, and a ``.rl`` file
allows one open connection per process. The store owns a single worker thread
holding the only connection; every public method runs on it. That makes the
store safe to call from FastAPI / LangGraph thread pools.
"""
from __future__ import annotations

import atexit
import hashlib
import json
import queue
import re
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any, Callable, Iterable

import relate

SCHEMA = [
    "CREATE CONSTRAINT session_id IF NOT EXISTS FOR (s:Session) REQUIRE s.id IS UNIQUE",
    "CREATE CONSTRAINT tool_name IF NOT EXISTS FOR (t:Tool) REQUIRE t.name IS UNIQUE",
    "CREATE CONSTRAINT entity_key IF NOT EXISTS FOR (e:Entity) REQUIRE e.key IS UNIQUE",
    "CREATE CONSTRAINT step_ts IF NOT EXISTS FOR ()-[r:STEP]-() REQUIRE r.ts IS :: INTEGER",
    "CREATE CONSTRAINT step_ts_nn IF NOT EXISTS FOR ()-[r:STEP]-() REQUIRE r.ts IS NOT NULL",
]


def now_ms() -> int:
    return int(time.time() * 1000)


def args_fingerprint(tool: str, args: Any) -> str:
    """Stable hash of tool + args, used for loop detection and result reuse."""
    canon = json.dumps(args, sort_keys=True, default=str)
    return hashlib.sha1(f"{tool}|{canon}".encode()).hexdigest()[:16]


def norm_name(name: str) -> str:
    """Spelling-insensitive form of a name: letters and digits only, lower
    case. 'NIFTY_500', 'Nifty 500' and 'NIFTY500' -> 'nifty500'; 'Axis Mid Cap'
    and 'Axis Midcap' -> 'axismidcap'. Used for entity keys and lookups."""
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


@dataclass
class Entity:
    kind: str  # e.g. "Fund", "Scheme", "Index", "Category"
    name: str

    @property
    def key(self) -> str:
        return f"{self.kind}:{norm_name(self.name)}"


RESULT_MAX_CHARS = 4000  # full-ish tool output kept per step (recall_step_result)


class TrajectoryStore:
    def __init__(self, path: str = ":memory:"):
        self.path = path
        # One daemon thread owns the connection. A daemon thread (not a
        # ThreadPoolExecutor) is still alive while atexit handlers run, so the
        # atexit close below can reach it; otherwise relate's native handle is
        # finalised after the interpreter and panics.
        self._jobs: queue.Queue = queue.Queue()
        self._worker = threading.Thread(target=self._serve, name="relate", daemon=True)
        self._worker.start()
        self._conn: relate.Connection | None = None
        self._closed = False
        self._call(self._open)
        atexit.register(self.close)

    # ------------------------------------------------------------------ infra
    def _serve(self) -> None:
        while True:
            fn, fut = self._jobs.get()
            if fn is None:
                return
            try:
                fut.set_result(fn())
            except BaseException as e:  # surfaced to the caller
                fut.set_exception(e)

    def _call(self, fn: Callable[[], Any]) -> Any:
        if threading.current_thread() is self._worker:
            return fn()
        fut: Future = Future()
        self._jobs.put((fn, fut))
        return fut.result()

    def _open(self) -> None:
        self._conn = relate.connect(self.path)
        for stmt in SCHEMA:
            self._conn.execute(stmt)

    def _q(self, cypher: str, params: dict | None = None) -> list[dict]:
        """Run a query on the owner thread and return plain dict rows."""
        def run():
            return [dict(r) for r in self._conn.execute(cypher, params or {})]
        return self._call(run)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True

        def run():
            if self._conn is not None:
                self._conn.close()
                self._conn = None
        self._call(run)
        self._jobs.put((None, None))
        atexit.unregister(self.close)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ----------------------------------------------------------------- writes
    def start_session(self, session_id: str, **props: Any) -> None:
        self._q(
            "MERGE (s:Session {id: $id}) "
            "ON CREATE SET s.started_at = $now, s.next_seq = 0 "
            "SET s += $props",
            {"id": session_id, "now": now_ms(), "props": props},
        )

    def record_step(
        self,
        session_id: str,
        tool: str,
        args: dict | None = None,
        *,
        ok: bool = True,
        result: Any = None,
        error: str | None = None,
        tokens: int = 0,
        duration_ms: int | None = None,
        entities: Iterable[Entity] = (),
        ts: int | None = None,
        result_max_chars: int = RESULT_MAX_CHARS,
    ) -> str:
        """Append one tool call to the session timeline. Returns the step id.

        ``ts`` may be in the past (backfill); ordering is by ts, not insert order.
        If the same tool+args failed earlier in this session, a RETRY_OF edge
        is drawn to the most recent such failure.
        """
        args = args or {}
        fp = args_fingerprint(tool, args)
        preview = None if result is None else str(result)[:result_max_chars]
        ts = now_ms() if ts is None else int(ts)

        def run():
            c = self._conn
            c.execute("MERGE (s:Session {id: $id}) ON CREATE SET s.started_at = $ts, s.next_seq = 0",
                      {"id": session_id, "ts": ts})
            seq = c.execute(
                "MATCH (s:Session {id: $id}) SET s.next_seq = s.next_seq + 1 RETURN s.next_seq AS n",
                {"id": session_id},
            ).single()["n"]
            step_id = f"{session_id}-{seq}"
            c.execute(
                """
                MATCH (s:Session {id: $sid})
                MERGE (tool:Tool {name: $tool})
                CREATE (s)-[:STEP {ts: $ts, seq: $seq, tokens: $tokens}]->
                       (st:Step {id: $step_id, tool: $tool, args_json: $args_json, fp: $fp,
                                 ok: $ok, error: $error, result_preview: $preview,
                                 duration_ms: $duration_ms})-[:CALLED]->(tool)
                """,
                {"sid": session_id, "tool": tool, "ts": ts, "seq": seq, "tokens": int(tokens),
                 "step_id": step_id, "args_json": json.dumps(args, default=str), "fp": fp,
                 "ok": ok, "error": error, "preview": preview, "duration_ms": duration_ms},
            )
            for e in entities:
                c.execute(
                    "MATCH (st:Step {id: $step_id}) "
                    "MERGE (e:Entity {key: $key}) ON CREATE SET e.kind = $kind, e.name = $name, e.norm = $norm "
                    "MERGE (st)-[:ABOUT]->(e)",
                    {"step_id": step_id, "key": e.key, "kind": e.kind, "name": e.name,
                     "norm": norm_name(e.name)},
                )
            # Link to the latest earlier failure of the same call in this session.
            c.execute(
                """
                MATCH (s:Session {id: $sid})-[t:STEP]->(prev:Step {fp: $fp, ok: false})
                WHERE t.ts <= $ts AND prev.id <> $step_id
                WITH prev ORDER BY t.ts DESC LIMIT 1
                MATCH (st:Step {id: $step_id})
                MERGE (st)-[:RETRY_OF]->(prev)
                """,
                {"sid": session_id, "fp": fp, "ts": ts, "step_id": step_id},
            )
            return step_id

        return self._call(run)

    def set_step_props(self, step_id: str, props: dict[str, Any]) -> None:
        """Add / overwrite properties on one Step (e.g. the chart a turn showed)."""
        self._q("MATCH (st:Step {id: $id}) SET st += $props", {"id": step_id, "props": props})

    def link_spawned(self, parent_step_id: str, child_step_ids: Iterable[str]) -> None:
        """(:Step parent)-[:SPAWNED]->(:Step child): a sub-agent `task` step and
        the steps the sub-agent made while running it."""
        for child in child_step_ids:
            self._q(
                "MATCH (p:Step {id: $p}), (c:Step {id: $c}) MERGE (p)-[:SPAWNED]->(c)",
                {"p": parent_step_id, "c": child},
            )

    # ------------------------------------------------------------------ reads
    def latest_steps(self, session_id: str, n: int = 10, skip: int = 0) -> list[dict]:
        """Newest-first page of a session's timeline (the cookbook's per-turn read)."""
        return self._q(
            """
            MATCH (:Session {id: $sid})-[t:STEP]->(st:Step)
            RETURN t.seq AS seq, t.ts AS ts, t.tokens AS tokens, st.id AS id, st.tool AS tool,
                   st.args_json AS args, st.ok AS ok, st.error AS error,
                   st.result_preview AS result, st.duration_ms AS duration_ms
            ORDER BY t.ts DESC, t.seq DESC SKIP $skip LIMIT $n
            """,
            {"sid": session_id, "n": n, "skip": skip},
        )

    def steps_since(self, session_id: str, since_ms: int) -> list[dict]:
        """Everything after a cutoff, oldest first (resume after a crash / disconnect)."""
        return self._q(
            """
            MATCH (:Session {id: $sid})-[t:STEP]->(st:Step)
            WHERE t.ts > $since
            RETURN t.seq AS seq, t.ts AS ts, st.tool AS tool, st.args_json AS args, st.ok AS ok
            ORDER BY t.ts ASC, t.seq ASC
            """,
            {"sid": session_id, "since": since_ms},
        )

    def budget(self, session_id: str | None = None) -> list[dict]:
        """Step count and tokens per session. Reads relationships only."""
        return self._q(
            """
            MATCH (s:Session)-[t:STEP]->()
            WHERE $sid IS NULL OR s.id = $sid
            RETURN s.id AS session, count(t) AS steps, sum(t.tokens) AS tokens,
                   min(t.ts) AS first_ts, max(t.ts) AS last_ts
            ORDER BY last_ts DESC
            """,
            {"sid": session_id},
        )

    def detect_loop(self, session_id: str, window: int = 8, threshold: int = 3) -> list[dict]:
        """Identical tool+args repeated >= threshold times in the last `window` steps.

        A retry that eventually succeeded is normal and is NOT flagged. Flagged:
          * redundant - every attempt succeeded (agent re-ran a call it already has)
          * stuck     - the most recent attempt still failed
        """
        return self._q(
            """
            MATCH (:Session {id: $sid})-[t:STEP]->(st:Step)
            WITH st, t ORDER BY t.ts DESC, t.seq DESC LIMIT $window
            WITH st.tool AS tool, st.fp AS fp, st.args_json AS args, count(*) AS times,
                 sum(CASE WHEN st.ok THEN 0 ELSE 1 END) AS failures,
                 collect(st.ok) AS oks_newest_first
            WHERE times >= $threshold AND (failures = 0 OR NOT oks_newest_first[0])
            RETURN tool, args, times, failures,
                   CASE WHEN failures = 0 THEN 'redundant' ELSE 'stuck' END AS kind
            ORDER BY times DESC
            """,
            {"sid": session_id, "window": window, "threshold": threshold},
        )

    def failures(self, session_id: str) -> list[dict]:
        """Failed steps, and whether a later retry of the same call succeeded."""
        return self._q(
            """
            MATCH (:Session {id: $sid})-[t:STEP]->(f:Step {ok: false})
            OPTIONAL MATCH (r:Step)-[:RETRY_OF*1..5]->(f)
            WITH t, f, collect(r.ok) AS retry_oks
            RETURN t.seq AS seq, f.tool AS tool, f.args_json AS args, f.error AS error,
                   any(x IN retry_oks WHERE x) AS recovered, size(retry_oks) AS retries
            ORDER BY t.ts ASC
            """,
            {"sid": session_id},
        )

    def find_prior_result(self, tool: str, args: dict, max_age_ms: int,
                          exclude_session: str | None = None) -> dict | None:
        """Has ANY session already run this exact call successfully, recently?"""
        rows = self._q(
            """
            MATCH (s:Session)-[t:STEP]->(st:Step {fp: $fp, ok: true})
            WHERE t.ts >= $min_ts AND ($ex IS NULL OR s.id <> $ex)
            RETURN s.id AS session, st.id AS step, t.ts AS ts, st.result_preview AS result
            ORDER BY t.ts DESC LIMIT 1
            """,
            {"fp": args_fingerprint(tool, args), "min_ts": now_ms() - max_age_ms, "ex": exclude_session},
        )
        return rows[0] if rows else None

    def entity_history(self, kind: str, name: str, limit: int = 20) -> list[dict]:
        """Every step, in any session, that touched an entity of this kind whose
        name contains `name`, ignoring case, spaces and punctuation: 'HDFC Flexi
        Cap Fund' matches 'HDFC Flexi Cap Fund - Growth', 'Axis Mid Cap' matches
        'Axis Midcap Fund', 'Nifty 500' matches 'NIFTY_500'. Newest first."""
        return self._q(
            """
            MATCH (e:Entity)<-[:ABOUT]-(st:Step)<-[t:STEP]-(s:Session)
            WHERE e.kind = $kind AND e.norm CONTAINS $q
            WITH DISTINCT s, t, st
            RETURN s.id AS session, st.id AS step, t.ts AS ts, st.tool AS tool,
                   st.args_json AS args, st.ok AS ok, st.result_preview AS result
            ORDER BY t.ts DESC, t.seq ASC LIMIT $limit
            """,
            {"kind": kind, "q": norm_name(name), "limit": limit},
        )

    def related_entities(self, kind: str, name: str, limit: int = 10) -> list[dict]:
        """Entities that were analysed in the same steps as this one (co-occurrence)."""
        return self._q(
            """
            MATCH (e:Entity {key: $key})<-[:ABOUT]-(st:Step)-[:ABOUT]->(o:Entity)
            WHERE o.key <> e.key
            RETURN o.kind AS kind, o.name AS name, count(DISTINCT st) AS together
            ORDER BY together DESC LIMIT $limit
            """,
            {"key": Entity(kind, name).key, "limit": limit},
        )

    def sessions_with_tool(self, tool: str, limit: int = 50) -> list[dict]:
        """Sessions that called `tool`, most recently active first, with the
        first call's args and the call count (e.g. tool=TURN -> a chat list)."""
        return self._q(
            """
            MATCH (s:Session)-[t:STEP]->(st:Step {tool: $tool})
            WITH s, t, st ORDER BY t.ts ASC
            WITH s, collect(st.args_json) AS args, count(st) AS calls,
                 min(t.ts) AS first_ts, max(t.ts) AS last_ts
            RETURN s.id AS session, args[0] AS first_args, calls, first_ts, last_ts
            ORDER BY last_ts DESC LIMIT $limit
            """,
            {"tool": tool, "limit": limit},
        )

    def session_calls(self, session_id: str, tool: str) -> list[dict]:
        """Every call of `tool` in one session, oldest first."""
        return self._q(
            """
            MATCH (:Session {id: $sid})-[t:STEP]->(st:Step {tool: $tool})
            RETURN st.id AS id, t.ts AS ts, st.args_json AS args, st.ok AS ok,
                   st.error AS error, st.result_preview AS result,
                   st.chart_json AS chart_json
            ORDER BY t.ts ASC, t.seq ASC
            """,
            {"sid": session_id, "tool": tool},
        )

    def delete_session(self, session_id: str) -> int:
        """Remove a session and all its steps. Returns the number of steps removed."""
        def run():
            c = self._conn
            n = c.execute(
                "MATCH (:Session {id: $sid})-[:STEP]->(st:Step) RETURN count(st) AS n",
                {"sid": session_id},
            ).single()["n"]
            c.execute("MATCH (:Session {id: $sid})-[:STEP]->(st:Step) DETACH DELETE st", {"sid": session_id})
            c.execute("MATCH (s:Session {id: $sid}) DETACH DELETE s", {"sid": session_id})
            return n
        return self._call(run)

    def migrate_entities(self, no_result_link_tools: Iterable[str] = ()) -> dict:
        """Idempotent clean-up of Entity nodes (safe to run on every start):
        1. re-key every entity to its spelling-insensitive key, merging
           duplicates ('NIFTY_500' into 'NIFTY500') and moving their links;
        2. drop Fund/Scheme links that search/list tools made from candidate
           lists (they are not what the step was about);
        3. delete entities no step links to any more.
        Returns counts of what changed."""
        stats = {"merged": 0, "rekeyed": 0, "unlinked": 0, "orphans_deleted": 0}

        def run():
            c = self._conn
            ents = [dict(r) for r in c.execute("MATCH (e:Entity) RETURN e.key AS key, e.kind AS kind, e.name AS name")]
            groups: dict[str, list[dict]] = {}
            for e in ents:
                groups.setdefault(Entity(e["kind"], e["name"]).key, []).append(e)
            for new_key, members in groups.items():
                canon = next((m for m in members if m["key"] == new_key), members[0])
                for m in members:
                    if m is canon:
                        continue
                    c.execute(
                        "MATCH (st:Step)-[:ABOUT]->(old:Entity {key: $old}) "
                        "MATCH (keep:Entity {key: $keep}) MERGE (st)-[:ABOUT]->(keep)",
                        {"old": m["key"], "keep": canon["key"]},
                    )
                    c.execute("MATCH (old:Entity {key: $old}) DETACH DELETE old", {"old": m["key"]})
                    stats["merged"] += 1
                if canon["key"] != new_key:
                    c.execute("MATCH (e:Entity {key: $old}) SET e.key = $new",
                              {"old": canon["key"], "new": new_key})
                    stats["rekeyed"] += 1
                c.execute("MATCH (e:Entity {key: $k}) SET e.norm = $n",
                          {"k": new_key, "n": norm_name(canon["name"])})
            tools = list(no_result_link_tools)
            if tools:
                n = c.execute(
                    "MATCH (st:Step)-[r:ABOUT]->(e:Entity) WHERE st.tool IN $tools "
                    "AND e.kind IN ['Fund', 'Scheme'] RETURN count(r) AS n", {"tools": tools},
                ).single()["n"]
                if n:
                    c.execute(
                        "MATCH (st:Step)-[r:ABOUT]->(e:Entity) WHERE st.tool IN $tools "
                        "AND e.kind IN ['Fund', 'Scheme'] DELETE r", {"tools": tools},
                    )
                stats["unlinked"] = n
            orphans = [r["key"] for r in c.execute(
                "MATCH (e:Entity) OPTIONAL MATCH (st:Step)-[:ABOUT]->(e) "
                "WITH e, count(st) AS n WHERE n = 0 RETURN e.key AS key")]
            for k in orphans:
                c.execute("MATCH (e:Entity {key: $k}) DETACH DELETE e", {"k": k})
            stats["orphans_deleted"] = len(orphans)
            return stats

        return self._call(run)

    def session_subgraph(self, session_id: str) -> dict:
        """One chat as graph data: its steps (in order) and every link out of
        them - CALLED tool, ABOUT entities, RETRY_OF, SPAWNED. Read-only."""
        steps = self._q(
            """
            MATCH (:Session {id: $sid})-[t:STEP]->(st:Step)
            RETURN st.id AS id, st.tool AS tool, st.ok AS ok, t.seq AS seq, t.ts AS ts,
                   t.tokens AS tokens, st.args_json AS args
            ORDER BY t.ts ASC, t.seq ASC
            """,
            {"sid": session_id},
        )
        about = self._q(
            """
            MATCH (:Session {id: $sid})-[:STEP]->(st:Step)-[:ABOUT]->(e:Entity)
            RETURN st.id AS step, e.key AS key, e.kind AS kind, e.name AS name
            """,
            {"sid": session_id},
        )
        retry = self._q(
            "MATCH (:Session {id: $sid})-[:STEP]->(st:Step)-[:RETRY_OF]->(p:Step) "
            "RETURN st.id AS step, p.id AS retry_of",
            {"sid": session_id},
        )
        spawned = self._q(
            "MATCH (:Session {id: $sid})-[:STEP]->(st:Step)-[:SPAWNED]->(c:Step) "
            "RETURN st.id AS parent, c.id AS child",
            {"sid": session_id},
        )
        return {"session": session_id, "steps": steps, "about": about,
                "retry_of": retry, "spawned": spawned}

    def top_entities(self, limit: int = 15) -> list[dict]:
        """Entities touched by the most chats - the cross-chat hubs."""
        return self._q(
            """
            MATCH (s:Session)-[:STEP]->(:Step)-[:ABOUT]->(e:Entity)
            WITH e, count(DISTINCT s) AS chats, count(*) AS steps
            RETURN e.kind AS kind, e.name AS name, e.key AS key, chats, steps
            ORDER BY chats DESC, steps DESC LIMIT $limit
            """,
            {"limit": limit},
        )

    def entity_sessions(self, kind: str, name: str) -> list[dict]:
        """Which chats touched one entity, with how many steps and when last."""
        return self._q(
            """
            MATCH (s:Session)-[t:STEP]->(st:Step)-[:ABOUT]->(e:Entity {key: $key})
            WITH s, count(st) AS steps, max(t.ts) AS last_ts
            RETURN s.id AS session, steps, last_ts ORDER BY last_ts DESC
            """,
            {"key": Entity(kind, name).key},
        )

    def spawned_in_session(self, session_id: str) -> dict[str, list[str]]:
        """{task step id: [ids of the steps its sub-agent made]} for one session."""
        out: dict[str, list[str]] = {}
        for r in self._q(
            "MATCH (:Session {id: $sid})-[:STEP]->(p:Step)-[:SPAWNED]->(c:Step) "
            "RETURN p.id AS p, c.id AS c ORDER BY c.id",
            {"sid": session_id},
        ):
            out.setdefault(r["p"], []).append(r["c"])
        return out

    def step_result(self, step_id: str) -> dict | None:
        """Full stored result of one step (up to RESULT_MAX_CHARS)."""
        rows = self._q(
            "MATCH (s:Session)-[t:STEP]->(st:Step {id: $id}) "
            "RETURN st.id AS id, s.id AS session, t.ts AS ts, st.tool AS tool, "
            "st.args_json AS args, st.ok AS ok, st.error AS error, st.result_preview AS result",
            {"id": step_id},
        )
        if not rows:
            return None
        out = rows[0]
        out["spawned_by"] = [r["id"] for r in self._q(
            "MATCH (p:Step)-[:SPAWNED]->(:Step {id: $id}) RETURN p.id AS id", {"id": step_id})]
        out["spawned"] = [r["id"] for r in self._q(
            "MATCH (:Step {id: $id})-[:SPAWNED]->(c:Step) RETURN c.id AS id", {"id": step_id})]
        return out

    def recent_across_sessions(self, n: int = 10) -> list[dict]:
        """Newest steps across all sessions. `seq` breaks ties on equal timestamps."""
        return self._q(
            """
            MATCH (s:Session)-[t:STEP]->(st:Step)
            RETURN s.id AS session, t.seq AS seq, t.ts AS ts, st.tool AS tool, st.ok AS ok
            ORDER BY t.ts DESC, t.seq ASC LIMIT $n
            """,
            {"n": n},
        )

    # -------------------------------------------------------- prompt helpers
    def context_block(self, session_id: str, n: int = 8, preview_chars: int = 600) -> str:
        """Compact 'what I've done so far' text to inject into the next LLM turn.

        Long results are cut and explicitly marked, with the step id, so the
        model knows the rest exists and can fetch it instead of guessing.
        """
        steps = list(reversed(self.latest_steps(session_id, n)))
        if not steps:
            return "No previous tool calls in this session."
        lines = [f"Last {len(steps)} actions in this session (oldest first):"]
        for s in steps:
            status = "ok" if s["ok"] else f"FAILED: {s['error']}"
            res = ""
            if s["ok"] and s["result"]:
                r = s["result"]
                if len(r) > preview_chars:
                    r = (r[:preview_chars] + f" ...[TRUNCATED - full result: "
                         f"recall_step_result('{s['id']}')]")
                res = f" -> {r}"
            lines.append(f"  [{s['id']}] {s['tool']}({s['args']}) [{status}]{res}")
        loops = self.detect_loop(session_id)
        for lp in loops:
            if lp["kind"] == "redundant":
                advice = "You already have its result above; reuse it instead of calling again."
            else:
                advice = "It keeps failing; change approach or tell the user."
            lines.append(
                f"WARNING: {lp['tool']}({lp['args']}) was called {lp['times']} times recently "
                f"({lp['failures']} failed). {advice}"
            )
        return "\n".join(lines)
