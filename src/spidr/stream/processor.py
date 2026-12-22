"""The Tier-1 stream processor: txns -> R1 score -> scores / alerts, state in Redis.

    uv run --extra stream python -m spidr.stream.processor

Adaptive micro-batches: block (up to ``SPIDR_BATCH_WAIT_MS``) for one message, then take
whatever else is already waiting, up to ``SPIDR_BATCH_MAX``. A quiet stream is scored a
message at a time with no added wait; under load the batches grow. Per batch:
featurize against the graph state and insert (``OnlineScorer``), score with the
in-process booster, publish every score, explain and publish alerts (TreeSHAP, alerts
only), and write hot aggregates to Redis in one pipeline.

**State and restarts.** The graph state must be the replay of the whole stream before
the first message (see ``scorer``), so on a fresh start the processor builds it from
the training-schema frame (transfers before ``SPIDR_REPLAY_FROM``) and caches that as
a "warm" snapshot. While running it snapshots state + the last folded offset every
``SPIDR_SNAPSHOT_EVERY_S`` (written by a forked child, so scoring doesn't pause; inline
where there is no fork) and on SIGTERM. A snapshot is taken only once the broker has
acknowledged every score up to its offset, so a crash can't lose one. A restart restores
the snapshot and resumes at that offset: messages after it are re-read and re-scored, so
features have no gap and are exactly what an uninterrupted run computes; downstream
sees those scores twice (at-least-once; ``txn_id`` identifies duplicates). The snapshot is checked
against the topic (the message at its offset must carry its ``txn_id``), so a snapshot
from an earlier topic falls back to the warm state.
"""

from __future__ import annotations

import json
import os
import signal
import time
import warnings
from collections import deque
from pathlib import Path

import numpy as np

from spidr.monitoring.drift import DriftMonitor
from spidr.stream.bundle import Bundle
from spidr.stream.common import Settings, ensure_topics, replay_start
from spidr.stream.scorer import OnlineScorer

# The snapshot child only pickles plain Python objects and exits; it never touches the
# Kafka/Redis client threads that make the parent multi-threaded.
warnings.filterwarnings("ignore", message=".*use of fork\\(\\) may lead to deadlocks.*")

ALERTS_KEPT = 1000  # Redis list of recent alerts
ACCOUNT_TTL_S = 6 * 3600  # hot account hashes expire (wall clock) when idle


class BatchHandler:
    """Messages in, (score payloads, alert payloads) out. No I/O."""

    def __init__(self, scorer: OnlineScorer, alert_tag: str, drift: DriftMonitor | None = None):
        self.scorer = scorer
        self.alert_tag = alert_tag
        self.threshold = scorer.bundle.thresholds[alert_tag]
        self.rates = scorer.bundle.usd_rates
        self.drift = drift

    def handle(self, msgs: list[dict]) -> tuple[list[dict], list[dict]]:
        scores, X = self.scorer.score(msgs)
        if self.drift is not None:
            self.drift.observe(scores, X)
        now = time.time()
        out = []
        for m, s in zip(msgs, scores.tolist(), strict=True):
            p = {
                "txn_id": m["txn_id"],
                "ts": m["ts"],
                "src": f"{m['from_bank']}:{m['from_account']}",
                "dst": f"{m['to_bank']}:{m['to_account']}",
                "amount_usd": m["amount_paid"] / self.rates[m["payment_currency"]],
                "format": m["payment_format"],
                "score": s,
                "alert": s > self.threshold,
                "produced_at": m.get("produced_at"),
                "scored_at": now,
            }
            for k in ("is_laundering", "pattern", "attempt_id"):  # ground truth, demo only
                if k in m:
                    p[k] = m[k]
            out.append(p)
        hit = np.flatnonzero(scores > self.threshold)
        alerts = []
        for i, ex in zip(hit, self.scorer.explain(X[hit]) if hit.size else [], strict=True):
            alerts.append(out[i] | {"threshold": self.threshold, "top_features": ex})
        return out, alerts


def write_redis(pipe, scores: list[dict], alerts: list[dict], stats: dict) -> None:
    for p in scores:
        key = f"spidr:acct:{p['src']}"
        pipe.hset(key, mapping={"last_score": p["score"], "last_ts": p["ts"]})
        pipe.hincrby(key, "n", 1)
        if p["alert"]:
            pipe.hincrby(key, "alerts", 1)
        pipe.expire(key, ACCOUNT_TTL_S)
    for a in alerts:
        pipe.lpush("spidr:alerts", json.dumps(a))
    if alerts:
        pipe.ltrim("spidr:alerts", 0, ALERTS_KEPT - 1)
    pipe.hincrby("spidr:stats", "processed", len(scores))
    pipe.hincrby("spidr:stats", "alerts", len(alerts))
    pipe.hset("spidr:stats", mapping=stats)
    pipe.execute()


class Publisher:
    """Kafka producer wrapper that knows whether everything published was acknowledged."""

    def __init__(self, producer):
        self.producer = producer
        self.error = None  # first delivery failure, if any

    def on_delivery(self, err, _msg) -> None:
        if err is not None and self.error is None:
            self.error = err

    def publish(self, topic: str, payloads: list[dict]) -> None:
        for p in payloads:
            kw = {"key": p["src"], "value": json.dumps(p), "on_delivery": self.on_delivery}
            while True:
                try:
                    self.producer.produce(topic, **kw)
                    break
                except BufferError:  # local queue full: let deliveries drain, then retry
                    self.producer.poll(0.1)

    def confirm(self, timeout_s: float = 30) -> None:
        """Block until every message is acknowledged; raise if any wasn't."""
        left = self.producer.flush(timeout_s)
        if left or self.error is not None:
            raise RuntimeError(f"{left} messages unacknowledged, delivery error: {self.error}")


def snapshot_paths(cfg: Settings) -> tuple[Path, Path]:
    stem = f"{Path(cfg.bundle).name}_{cfg.variant}_{cfg.replay_from}"
    d = Path(cfg.snapshot_dir)
    return d / f"{stem}.pkl", d / f"{stem}_warm.pkl"


def warm_scorer(cfg: Settings, bundle: Bundle) -> OnlineScorer:
    _, warm = snapshot_paths(cfg)
    if warm.exists():
        return OnlineScorer.restore(bundle, warm)
    from spidr.data.prepare import load_ibm_frame

    t0 = time.perf_counter()
    df = load_ibm_frame(cfg.data_root, cfg.variant)
    start = replay_start(df, cfg.replay_from)
    s = OnlineScorer(bundle)
    s.warm(df[:start])
    s.compact_ids()
    s.snapshot(warm)
    print(
        f"warmed on {start:,} transfers in {time.perf_counter() - t0:.0f}s "
        f"({s.state.n_edges():,} edges in window)",
        flush=True,
    )
    return s


def snapshot_in_background(scorer: OnlineScorer, path: Path) -> int | None:
    """Fork a child that writes the snapshot from its copy-on-write view of the state.

    Returns the child's pid, or None after writing inline (no fork, e.g. on Windows).
    The child touches no Kafka/Redis handles and leaves with ``os._exit``.
    """
    if not hasattr(os, "fork"):
        scorer.snapshot(path)
        return None
    pid = os.fork()
    if pid == 0:  # child
        code = 1
        try:
            scorer.snapshot(path)
            code = 0
        finally:
            os._exit(code)
    return pid


def next_batch(consumer, batch_max: int, wait_s: float) -> list:
    """One message (blocking up to ``wait_s``) plus whatever is already buffered."""
    first = consumer.poll(wait_s)
    if first is None:
        return []
    return (
        [first, *consumer.consume(num_messages=batch_max - 1, timeout=0)]
        if batch_max > 1
        else [first]
    )


def _first_message(consumer, tp, timeout_s: float = 5.0):
    consumer.assign([tp])
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        m = consumer.poll(0.5)
        if m is not None and not m.error():
            return m
    return None


def start(cfg: Settings, bundle: Bundle, consumer) -> OnlineScorer:
    """Restore the newest valid state and position the consumer right after it."""
    from confluent_kafka import TopicPartition

    snap, _ = snapshot_paths(cfg)
    if snap.exists():
        s = OnlineScorer.restore(bundle, snap)
        m = (
            _first_message(consumer, TopicPartition(cfg.topic("txns"), 0, s.offset))
            if s.offset >= 0
            else None
        )
        if m is not None and json.loads(m.value())["txn_id"] == s.last_txn_id:
            print(f"restored snapshot at offset {s.offset}, txn {s.last_txn_id}", flush=True)
            return s  # positioned just past the snapshot's offset
        print("snapshot doesn't match this topic; starting from the warm state", flush=True)
    s = warm_scorer(cfg, bundle)
    consumer.assign([TopicPartition(cfg.topic("txns"), 0, 0)])
    return s


def main() -> None:
    from confluent_kafka import Consumer, Producer

    cfg = Settings.from_env()
    ensure_topics(cfg.bootstrap, cfg.topic_prefix)
    bundle = Bundle.load(cfg.bundle)
    consumer = Consumer(
        {
            "bootstrap.servers": cfg.bootstrap,
            "group.id": "spidr-processor",
            "enable.auto.commit": False,  # the snapshot holds the position
            "auto.offset.reset": "earliest",
            "fetch.wait.max.ms": 10,
        }
    )
    producer = Producer({"bootstrap.servers": cfg.bootstrap, "linger.ms": 0, "acks": 1})
    publisher = Publisher(producer)
    rds = None
    if cfg.redis_url:
        import redis

        rds = redis.Redis.from_url(cfg.redis_url)
    scorer = start(cfg, bundle, consumer)
    monitor = None
    reference = bundle.meta.get("drift_reference")
    if rds is not None and reference:
        monitor = DriftMonitor(
            reference,
            bundle.feature_names,
            cfg.drift_window,
            cfg.drift_warn_at,
            cfg.drift_at,
            bundle.thresholds[cfg.alert_tag],
        )
    handler = BatchHandler(scorer, cfg.alert_tag, monitor)
    snap, _ = snapshot_paths(cfg)
    if rds is not None:
        rds.delete("spidr:drift")  # a new processor starts with an empty monitoring window
        rds.hset(
            "spidr:stats",
            mapping={
                "batch_max": cfg.batch_max,
                "alert_tag": cfg.alert_tag,
                "last_txn_id": scorer.last_txn_id,
            },
        )
        rds.set("spidr:ready", 1)  # the producer waits for this

    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    lat = deque(maxlen=20_000)  # produced_at -> published, ms
    last_snap = last_log = last_drift = time.time()
    child: int | None = None  # pid of a running snapshot writer
    n_total = n_window = 0
    print(f"processing (batch_max={cfg.batch_max}, alert at {cfg.alert_tag} FPR)", flush=True)
    while running:
        msgs = next_batch(consumer, cfg.batch_max, cfg.batch_wait_ms / 1000)
        batch, last_off = [], None
        for m in msgs:
            if m.error():
                print(f"consumer error: {m.error()}", flush=True)
                continue
            last_off = m.offset()
            d = json.loads(m.value())
            if d["txn_id"] > scorer.last_txn_id:  # re-read after a restart: already folded
                batch.append(d)
        if batch:
            scores, alerts = handler.handle(batch)
            publisher.publish(cfg.topic("scores"), scores)
            publisher.publish(cfg.topic("alerts"), alerts)
            producer.poll(0)
            done = time.time()
            lat.extend(1000 * (done - p["produced_at"]) for p in scores if p["produced_at"])
            n_total += len(batch)
            n_window += len(batch)
        if last_off is not None:
            scorer.offset = last_off
        now = time.time()
        if batch and rds is not None:
            stats = {"last_txn_id": scorer.last_txn_id, "last_ts": batch[-1]["ts"], "updated": now}
            write_redis(rds.pipeline(transaction=False), scores, alerts, stats)
            if monitor is not None and now - last_drift >= cfg.drift_every_s:
                report = monitor.report()
                if report is not None:
                    rds.set("spidr:drift", json.dumps(report))
                last_drift = now
        if now - last_log >= 10:
            p50, p95 = (
                (float(x) for x in np.percentile(lat, [50, 95])) if lat else (float("nan"),) * 2
            )
            rate = n_window / (now - last_log)
            print(
                f"  {n_total:,} scored, {rate:,.0f}/s, latency p50 {p50:.1f} ms p95 {p95:.1f} ms, "
                f"{scorer.state.n_edges():,} edges",
                flush=True,
            )
            if rds is not None:
                rds.hset(
                    "spidr:stats",
                    mapping={
                        "rate": rate,
                        "p50_ms": p50,
                        "p95_ms": p95,
                        "edges": scorer.state.n_edges(),
                    },
                )
            last_log, n_window = now, 0
        if child is not None and os.waitpid(child, os.WNOHANG)[0]:
            child = None
        if child is None and now - last_snap >= cfg.snapshot_every_s and scorer.offset >= 0:
            t0 = time.perf_counter()
            publisher.confirm()  # on failure: exit, and restart from the previous snapshot
            scorer.compact_ids()
            child = snapshot_in_background(scorer, snap)
            print(
                f"  snapshot at offset {scorer.offset} "
                f"(scoring paused {1000 * (time.perf_counter() - t0):.0f} ms)",
                flush=True,
            )
            last_snap = time.time()
    publisher.confirm()
    if child is not None:
        os.waitpid(child, 0)
    if rds is not None:
        rds.delete("spidr:ready")
    if scorer.offset >= 0:
        scorer.snapshot(snap)
        print(f"stopped; snapshot at offset {scorer.offset}", flush=True)
    consumer.close()


if __name__ == "__main__":
    main()
