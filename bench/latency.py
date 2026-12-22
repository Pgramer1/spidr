"""End-to-end latency of the running stream processor, swept over sustained rates.

    docker compose up -d redpanda redis processor        # no producer service
    uv run --extra stream python bench/latency.py --rates 200 500 1000 2000 --seconds 30

From the host, sends real transfers to ``txns`` at each fixed rate (continuing the
stream where the processor's state ends, so the graph stays in time order) and
consumes ``scores``. Latency = arrival of a transfer's score at this consumer minus
its ``produced_at``; both stamps come from this process's clock, so it covers the
whole path: produce -> broker -> processor (featurize, score, publish) -> broker ->
consumer. The first ``--warmup`` seconds of each step are left out. The sweep stops
once p95 passes ``--stop-ms``. With ``--tier2`` (ring-detector running too) each step also
reports the delay from a trigger's score to its ring alert, which grows if the detector
falls behind. Results are appended to ``results/bench_latency.json``.
"""

from __future__ import annotations

import argparse
import json
import platform
import threading
import time
from pathlib import Path

import numpy as np

from spidr.data.prepare import load_ibm_frame
from spidr.stream.common import Settings, ensure_topics, replay_end
from spidr.stream.scorer import to_messages


def ring_delays(cfg: Settings, start: int) -> dict:
    """Trigger score -> ring alert delay for the ring alerts published from ``start`` on."""
    from confluent_kafka import Consumer, TopicPartition

    c = Consumer({"bootstrap.servers": cfg.bootstrap, "group.id": f"bench-rings-{time.time()}"})
    c.assign([TopicPartition(cfg.topic("ring_alerts"), 0, start)])
    out, idle = [], time.time()
    while time.time() - idle < 5:  # the detector publishes every 2 s
        for m in c.consume(500, timeout=0.5):
            if not m.error():
                p = json.loads(m.value())
                out.append(1000 * (p["detected_at"] - p["trigger_scored_at"]))
                idle = time.time()
    c.close()
    if not out:
        return {"ring_alerts": 0}
    p50, p95 = np.percentile(out, [50, 95])
    return {
        "ring_alerts": len(out),
        "ring_p50_ms": round(float(p50), 1),
        "ring_p95_ms": round(float(p95), 1),
        "ring_max_ms": round(max(out), 1),
    }


def end_offset(cfg: Settings, topic: str) -> int:
    from confluent_kafka import Consumer, TopicPartition

    c = Consumer({"bootstrap.servers": cfg.bootstrap, "group.id": "bench-offsets"})
    _, hi = c.get_watermark_offsets(TopicPartition(cfg.topic(topic), 0), timeout=10)
    c.close()
    return hi


def run_step(cfg: Settings, msgs: list[dict], rate: float, warmup_s: float) -> dict:
    from confluent_kafka import Consumer, Producer, TopicPartition

    cons = Consumer(
        {
            "bootstrap.servers": cfg.bootstrap,
            "group.id": f"bench-{time.time()}",
            "fetch.wait.max.ms": 10,
        }
    )
    lo, hi = cons.get_watermark_offsets(TopicPartition(cfg.topic("scores"), 0), timeout=10)
    cons.assign([TopicPartition(cfg.topic("scores"), 0, hi)])
    want = {m["txn_id"] for m in msgs}
    sent_at: dict[int, float] = {}
    lat: dict[int, float] = {}
    done, flushed_at = threading.Event(), [0.0]

    def consume():
        while not done.is_set() or len(lat) < len(want):
            # block for one score, then drain what's buffered: arrival times stay exact
            # (a consume(n, timeout) would hold early arrivals until the batch fills)
            first = cons.poll(0.05)
            batch = [first, *cons.consume(500, timeout=0)] if first is not None else []
            for m in batch:
                if m.error():
                    continue
                now = time.time()
                p = json.loads(m.value())
                t = p["txn_id"]
                if t in want and t not in lat:
                    lat[t] = 1000 * (now - p["produced_at"])
            if done.is_set() and time.time() - flushed_at[0] > 30:  # give up on stragglers
                break

    th = threading.Thread(target=consume, daemon=True)
    th.start()
    prod = Producer({"bootstrap.servers": cfg.bootstrap, "linger.ms": 1, "acks": 1})
    t0 = time.perf_counter()
    for i, m in enumerate(msgs):
        wait = t0 + i / rate - time.perf_counter()
        if wait > 0:
            time.sleep(wait)
        m["produced_at"] = time.time()
        sent_at[m["txn_id"]] = time.perf_counter() - t0
        prod.produce(
            cfg.topic("txns"), key=f"{m['from_bank']}:{m['from_account']}", value=json.dumps(m)
        )
        prod.poll(0)
    prod.flush()
    elapsed = time.perf_counter() - t0
    flushed_at[0] = time.time()
    done.set()
    th.join()
    cons.close()
    v = np.array([ms for t, ms in lat.items() if sent_at[t] >= warmup_s])
    p50, p95, p99 = np.percentile(v, [50, 95, 99]) if v.size else (float("nan"),) * 3
    return {
        "target_rate": rate,
        "achieved_rate": round(len(msgs) / elapsed, 1),
        "sent": len(msgs),
        "scored": len(lat),
        "measured": int(v.size),
        "p50_ms": round(float(p50), 1),
        "p95_ms": round(float(p95), 1),
        "p99_ms": round(float(p99), 1),
        "max_ms": round(float(v.max()), 1) if v.size else None,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rates", type=float, nargs="+", default=[100, 200, 500, 1000, 2000, 4000])
    ap.add_argument("--seconds", type=float, default=30)
    ap.add_argument("--warmup", type=float, default=5)
    ap.add_argument("--stop-ms", type=float, default=1000)
    ap.add_argument("--label", default="", help="e.g. the processor's batch mode")
    ap.add_argument("--tier2", action="store_true", help="the ring detector is running too")
    args = ap.parse_args()

    import redis

    cfg = Settings.from_env()
    ensure_topics(cfg.bootstrap, cfg.topic_prefix)
    r = redis.Redis.from_url(cfg.redis_url)
    df = load_ibm_frame(cfg.data_root, cfg.variant)
    end = replay_end(df)
    steps = []
    for rate in args.rates:
        last = int(r.hget("spidr:stats", "last_txn_id") or -1)
        if last < 0:
            raise SystemExit("the processor hasn't scored anything yet (spidr:stats)")
        n = int(rate * args.seconds)
        if last + 1 + n > end:
            raise SystemExit("replay period exhausted; restart the stack from its warm state")
        rings_from = end_offset(cfg, "ring_alerts") if args.tier2 else 0
        res = run_step(cfg, to_messages(df[last + 1 : last + 1 + n]), rate, args.warmup)
        if args.tier2:
            res |= ring_delays(cfg, rings_from)
        steps.append(res)
        print(json.dumps(res), flush=True)
        if res["p95_ms"] > args.stop_ms or res["scored"] < res["sent"]:
            break
        time.sleep(2)
    ok = [s for s in steps if s["p95_ms"] < 100 and s["scored"] == s["sent"]]
    record = {
        "label": args.label,
        "tier2": args.tier2,
        "batch_max": int(r.hget("spidr:stats", "batch_max") or 0) or None,
        "when": time.strftime("%Y-%m-%d %H:%M"),
        "host": f"{platform.system()} {platform.release()}, {platform.processor()}",
        "seconds_per_step": args.seconds,
        "max_rate_p95_under_100ms": max((s["achieved_rate"] for s in ok), default=None),
        "steps": steps,
    }
    out = Path("results/bench_latency.json")
    prev = json.loads(out.read_text()) if out.exists() else []
    out.write_text(json.dumps([*prev, record], indent=1))
    print(json.dumps({k: v for k, v in record.items() if k != "steps"}), flush=True)


if __name__ == "__main__":
    main()
