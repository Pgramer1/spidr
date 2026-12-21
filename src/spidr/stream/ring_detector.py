"""Tier 2: turn transaction alerts into ring alerts.

    uv run --extra stream python -m spidr.stream.ring_detector

Consumes ``scores`` (every transfer with its Tier-1 score). Transfers above the edge
threshold (``SPIDR_RING_EDGE_TAG``, the validation 1%-FPR threshold by default) go into
a bounded ``RingGraph``; alerts (above the processor's alert threshold) mark accounts
to examine. Every ``SPIDR_RING_INTERVAL_S`` the detector grows the suspicious component
around each new alert, describes it (cycles, hubs, pattern guess), assigns it a stable
ring id and publishes to ``ring_alerts`` when a ring first reaches the minimum size or
grows. Ground-truth fields carried by the demo stream are copied into the ring alert
for evaluation only; nothing reads them to decide.
"""

from __future__ import annotations

import json
import os
import signal
import time
from collections import Counter

from spidr.stream.bundle import Bundle
from spidr.stream.common import Settings, ensure_topics
from spidr.stream.rings import Edge, RingGraph, RingTracker, candidate, describe

MIN_ACCOUNTS = 3
MIN_ALERTS = 2  # alerted transfers in the component


class RingDetector:
    """Score payloads in, ring alert payloads out. No I/O."""

    def __init__(self, edge_threshold: float, alert_threshold: float, window_s: int):
        self.edge_thr, self.alert_thr = edge_threshold, alert_threshold
        self.graph = RingGraph(window_s)
        self.tracker = RingTracker(ttl=window_s)
        self.alerted: set[int] = set()  # txn_ids of alerts still in the graph
        self.truth: dict[int, tuple[int, int]] = {}  # txn_id -> (is_laundering, attempt_id)
        self.pending: list[dict] = []  # alerts since the last interval
        self.expired: list[int] = []  # ring ids dropped at the last flush

    def add(self, p: dict) -> None:
        self.graph.advance(p["ts"])  # every transfer moves stream time, stored or not
        if p["score"] <= self.edge_thr:
            return
        self.graph.add(Edge(p["txn_id"], p["ts"], p["src"], p["dst"], p["amount_usd"], p["score"]))
        if "is_laundering" in p:
            self.truth[p["txn_id"]] = (p["is_laundering"], p.get("attempt_id", -1))
        if p["score"] > self.alert_thr:
            self.alerted.add(p["txn_id"])
            self.pending.append(p)

    def flush(self) -> list[dict]:
        """Examine the components around pending alerts; ring alerts to publish."""
        live = self.graph.by_txn.keys()
        self.alerted &= set(live)
        self.truth = {t: v for t, v in self.truth.items() if t in live}
        now_ts = self.graph.now
        self.expired = self.tracker.expire(now_ts)
        out, seen = [], set()
        for p in self.pending:
            comp = candidate(self.graph, p["src"])
            key = frozenset(e.txn_id for e in comp)
            if not comp or key in seen:
                continue
            seen.add(key)
            n_alerts = sum(e.txn_id in self.alerted for e in comp)
            shape = describe(comp)
            if len(shape.accounts) < MIN_ACCOUNTS or n_alerts < MIN_ALERTS:
                continue
            ring = self.tracker.update(shape, now_ts)
            if len(ring.txn_ids) <= ring.emitted_txns:
                continue  # nothing new since the last emission
            ring.emitted_txns = len(ring.txn_ids)
            out.append(self.payload(ring, n_alerts, p))
        self.pending = []
        return out

    def payload(self, ring, n_alerts: int, trigger: dict) -> dict:
        s = ring.shape
        lab = [self.truth[t] for t in ring.txn_ids if t in self.truth]
        attempts = Counter(a for y, a in lab if y == 1 and a >= 0)
        return {
            "ring_id": ring.ring_id,
            "accounts": sorted(ring.accounts),
            "txn_ids": sorted(ring.txn_ids),
            "edges": [  # the ring's transfers still in the window, for the graph view
                {
                    "txn_id": e.txn_id,
                    "ts": e.ts,
                    "src": e.src,
                    "dst": e.dst,
                    "amount_usd": e.amount,
                    "score": e.score,
                }
                for e in (self.graph.by_txn.get(t) for t in sorted(ring.txn_ids))
                if e is not None
            ],
            "ring_score": s.score,
            "pattern_guess": s.pattern_guess,
            "cycles": s.cycles[:10],
            "fan_in_hubs": s.fan_in_hubs,
            "fan_out_hubs": s.fan_out_hubs,
            "n_alerts": n_alerts,
            "merged_from": ring.merged_from,
            "first_seen": ring.first_seen,
            "detected_ts": self.graph.now,  # stream time
            "detected_at": time.time(),  # wall clock
            "trigger_txn_id": trigger["txn_id"],
            "trigger_scored_at": trigger.get("scored_at"),
            # ground truth (demo stream only): laundering share and attempts touched
            "truth_laundering_share": (sum(y for y, _ in lab) / len(lab)) if lab else None,
            "truth_attempts": dict(attempts),
        }


def main() -> None:
    from confluent_kafka import Consumer, Producer, TopicPartition

    cfg = Settings.from_env()
    ensure_topics(cfg.bootstrap, cfg.topic_prefix)
    b = Bundle.load(cfg.bundle)
    edge_tag = os.environ.get("SPIDR_RING_EDGE_TAG", "1%")
    interval = float(os.environ.get("SPIDR_RING_INTERVAL_S", "2"))
    det = RingDetector(b.thresholds[edge_tag], b.thresholds[cfg.alert_tag], b.window_h * 3600)
    cons = Consumer(
        {"bootstrap.servers": cfg.bootstrap, "group.id": "spidr-rings", "fetch.wait.max.ms": 10}
    )
    # Ring state is rebuilt from the scores still in the topic (it is a window of them).
    cons.assign([TopicPartition(cfg.topic("scores"), 0, 0)])
    prod = Producer({"bootstrap.servers": cfg.bootstrap, "linger.ms": 0})
    rds = None
    if cfg.redis_url:
        import redis

        rds = redis.Redis.from_url(cfg.redis_url)
    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    print(f"ring detector: edges above the {edge_tag} threshold, every {interval}s", flush=True)
    last = time.time()
    n_rings = 0
    while running:
        for m in cons.consume(2000, timeout=0.05):
            if not m.error():
                det.add(json.loads(m.value()))
        if time.time() - last >= interval:
            last = time.time()
            for r in det.flush():
                prod.produce(cfg.topic("ring_alerts"), key=str(r["ring_id"]), value=json.dumps(r))
                if rds is not None:
                    rds.hset("spidr:rings", r["ring_id"], json.dumps(r))
                n_rings += 1
            prod.poll(0)
            if rds is not None and det.expired:
                rds.hdel("spidr:rings", *det.expired)
            if rds is not None:
                rds.hset(
                    "spidr:stats",
                    mapping={
                        "ring_graph_edges": len(det.graph),
                        "rings_live": len(det.tracker.rings),
                    },
                )
    prod.flush(10)
    cons.close()
    print(f"stopped after {n_rings} ring alerts", flush=True)


if __name__ == "__main__":
    main()
