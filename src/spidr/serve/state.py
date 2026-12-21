"""What the API holds in memory: bounded feeds of the topics, and a graph replica.

Everything is bounded: recent alerts and rings are capped, latencies are a fixed-size
window, the per-account score cache is an LRU, and the graph replica is the same
windowed ``GraphState`` the processor uses.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import OrderedDict, deque

import numpy as np

from spidr.stream.bundle import Bundle
from spidr.stream.scorer import OnlineScorer

ALERTS_KEPT = 2000
RINGS_KEPT = 500
ACCOUNTS_KEPT = 200_000
LATENCIES_KEPT = 20_000
HISTORY_KEPT = 600  # stats ticks (10 min at 1 s)


class Feed:
    """Bounded in-memory view of scores / alerts / ring_alerts, plus 1 s stats ticks.

    Writers are Kafka consumer threads; readers are request handlers and SSE streams
    on the event loop. A lock guards the buffers; events reach SSE subscribers through
    ``loop.call_soon_threadsafe``.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.alerts: OrderedDict[int, dict] = OrderedDict()
        self.rings: OrderedDict[int, dict] = OrderedDict()
        self.accounts: OrderedDict[str, list] = OrderedDict()  # id -> [last_score, alerts]
        self.flagged_pairs: dict[tuple[str, str], int] = {}  # (src, dst) -> alerts in buffer
        self.latency_ms: deque[float] = deque(maxlen=LATENCIES_KEPT)
        self.history: deque[dict] = deque(maxlen=HISTORY_KEPT)
        self.processed = self.n_alerts = self.n_rings = 0
        self._tick_scored = self._tick_alerts = 0
        self._tick_lat: list[float] = []
        self.stream_ts: int | None = None
        self.subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = []

    # -- writers (consumer threads) ------------------------------------------------
    def add_scores(self, scores: list[dict]) -> None:
        with self.lock:
            for p in scores:
                self.processed += 1
                self._tick_scored += 1
                if p.get("produced_at"):
                    ms = 1000 * (p["scored_at"] - p["produced_at"])
                    self.latency_ms.append(ms)
                    self._tick_lat.append(ms)
                for acct in (p["src"], p["dst"]):
                    rec = self.accounts.pop(acct, None) or [None, 0]
                    rec[0] = p["score"] if acct == p["src"] else rec[0]
                    self.accounts[acct] = rec
                self.stream_ts = p["ts"]
            while len(self.accounts) > ACCOUNTS_KEPT:
                self.accounts.popitem(last=False)

    def add_alert(self, a: dict) -> None:
        with self.lock:
            self.n_alerts += 1
            self._tick_alerts += 1
            self.alerts[a["txn_id"]] = a
            pair = (a["src"], a["dst"])
            self.flagged_pairs[pair] = self.flagged_pairs.get(pair, 0) + 1
            rec = self.accounts.get(a["src"])
            if rec is not None:
                rec[1] += 1
            while len(self.alerts) > ALERTS_KEPT:
                _, old = self.alerts.popitem(last=False)
                op = (old["src"], old["dst"])
                self.flagged_pairs[op] -= 1
                if not self.flagged_pairs[op]:
                    del self.flagged_pairs[op]
        self._broadcast("alert", summary_alert(a))

    def add_ring(self, r: dict) -> None:
        with self.lock:
            if r["ring_id"] not in self.rings:
                self.n_rings += 1
            prev = [self.rings.pop(r["ring_id"], None)]
            prev += [self.rings.pop(rid, None) for rid in r.get("merged_from", [])]
            # time to detection counts from the first ring alert, not the latest update
            r = r | {
                "first_detected_ts": min(
                    [p["first_detected_ts"] for p in prev if p] + [r["detected_ts"]]
                )
            }
            self.rings[r["ring_id"]] = r
            while len(self.rings) > RINGS_KEPT:
                self.rings.popitem(last=False)
        self._broadcast("ring", summary_ring(r))

    # -- stats ---------------------------------------------------------------------
    def tick(self, dt: float, graph_edges: int | None = None) -> dict:
        with self.lock:
            lat = self._tick_lat or list(self.latency_ms)[-1000:]
            q = np.percentile(lat, [50, 95, 99]).tolist() if lat else [None] * 3
            s = {
                "t": time.time(),
                "throughput": self._tick_scored / dt,
                "alert_rate": self._tick_alerts / dt,
                "p50_ms": q[0],
                "p95_ms": q[1],
                "p99_ms": q[2],
                "processed": self.processed,
                "alerts": self.n_alerts,
                "rings": self.n_rings,
                "stream_ts": self.stream_ts,
                "graph_edges": graph_edges,
            }
            self._tick_scored = self._tick_alerts = 0
            self._tick_lat = []
            self.history.append(s)
        self._broadcast("stats", s)
        return s

    def latest_stats(self) -> dict | None:
        with self.lock:
            return self.history[-1] if self.history else None

    # -- SSE fan-out ---------------------------------------------------------------
    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        with self.lock:
            self.subscribers.append((asyncio.get_running_loop(), q))
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self.lock:
            self.subscribers = [(lp, x) for lp, x in self.subscribers if x is not q]

    def _broadcast(self, kind: str, data: dict) -> None:
        with self.lock:
            subs = list(self.subscribers)
        for loop, q in subs:
            loop.call_soon_threadsafe(_offer, q, (kind, data))


def _offer(q: asyncio.Queue, item) -> None:
    if q.full():  # a slow client loses its oldest events, never blocks the feed
        q.get_nowait()
    q.put_nowait(item)


def summary_alert(a: dict) -> dict:
    keys = ("txn_id", "ts", "src", "dst", "amount_usd", "format", "score")
    return {k: a[k] for k in keys}


def summary_ring(r: dict) -> dict:
    return {
        "ring_id": r["ring_id"],
        "pattern_guess": r["pattern_guess"],
        "ring_score": r["ring_score"],
        "n_accounts": len(r["accounts"]),
        "n_transfers": len(r["txn_ids"]),
        "n_alerts": r["n_alerts"],
        "first_seen": r["first_seen"],
        "detected_ts": r["detected_ts"],
        "first_detected_ts": r.get("first_detected_ts", r["detected_ts"]),
        "ttd_h": (r.get("first_detected_ts", r["detected_ts"]) - r["first_seen"]) / 3600,
    }


class GraphReplica:
    """A read replica of the processor's window graph, fed from ``txns``."""

    def __init__(self, bundle: Bundle):
        self.bundle = bundle
        self.scorer: OnlineScorer | None = None
        self.lock = threading.Lock()

    @property
    def ready(self) -> bool:
        return self.scorer is not None

    def load(self, scorer: OnlineScorer) -> None:
        with self.lock:
            self.scorer = scorer

    def apply(self, msgs: list[dict]) -> None:
        s = self.scorer
        if s is None:
            return
        msgs = [m for m in msgs if m["txn_id"] > s.last_txn_id]
        if msgs:
            with self.lock:
                s.fold(msgs)

    def score(self, msg: dict) -> tuple[float, list[dict], int]:
        with self.lock:
            p, X = self.scorer.score_readonly(msg)
            now = self.scorer.state.now
        return p, self.scorer.explain(X)[0], now

    def n_edges(self) -> int | None:
        s = self.scorer
        return s.state.n_edges() if s is not None else None

    def neighborhood(self, account: str, hops: int, cap: int) -> tuple[set, dict, bool]:
        """Accounts within ``hops`` and the window's (src, dst) -> count among them.

        Each account expands its ``cap`` busiest counterparties (both directions).
        """
        s = self.scorer
        with self.lock:
            start = s.ids.get(account)
            if start is None:
                return {account}, {}, False
            out_cp, in_cp = s.state.out_cp, s.state.in_cp
            nodes, frontier, edges, truncated = {start}, [start], {}, False
            for _ in range(hops):
                nxt = []
                for x in frontier:
                    nb = [(y, c, True) for y, c in (out_cp.get(x) or {}).items()]
                    nb += [(y, c, False) for y, c in (in_cp.get(x) or {}).items()]
                    if len(nb) > cap:
                        truncated = True
                        nb = sorted(nb, key=lambda t: -t[1])[:cap]
                    for y, c, is_out in nb:
                        edges[(x, y) if is_out else (y, x)] = c
                        if y not in nodes:
                            nodes.add(y)
                            nxt.append(y)
                frontier = nxt
            names = {i: s.keys.get(i, f"#{i}") for i in nodes}
        return (
            {names[i] for i in nodes},
            {(names[a], names[b]): c for (a, b), c in edges.items() if a in names and b in names},
            truncated,
        )
