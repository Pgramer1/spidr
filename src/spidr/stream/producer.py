"""Replay an IBM AML period onto the ``txns`` topic.

    uv run --extra stream python -m spidr.stream.producer --rate 500
    uv run --extra stream python -m spidr.stream.producer --speed 120 --limit 50000

``--rate`` sends a fixed number of transfers per second; ``--speed`` replays at that
multiple of stream time (60 = one simulated hour per minute). Transfers go out in
(timestamp, txn_id) order, from the first transfer of ``SPIDR_REPLAY_FROM`` to the end of
the evaluated period, each stamped with ``produced_at`` (wall-clock seconds) so the
end-to-end latency can be measured downstream.
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Iterable, Iterator
from pathlib import Path

from spidr.stream.common import Settings, ensure_topics, replay_end, replay_start


def paced(msgs: Iterable[dict], rate: float | None, speed: float | None) -> Iterator[dict]:
    """Yield messages on schedule: ``rate`` per second, or ``speed`` x stream time."""
    t0, ts0 = time.perf_counter(), None
    for i, m in enumerate(msgs):
        ts0 = m["ts"] if ts0 is None else ts0
        due = i / rate if rate else (m["ts"] - ts0) / speed if speed else 0.0
        wait = t0 + due - time.perf_counter()
        if wait > 0:
            time.sleep(wait)
        yield m


def injected_frame(df, path: str | Path, replay_from: str):
    """``df`` with the rings of a stress-test style config planted in ``replay_from``.

    Returns (frame, rings). Injection only adds transfers inside that period, so every
    transfer before it keeps its txn_id and the processor's warm state stays valid.
    """
    import yaml

    from spidr.synth.injector import PATTERNS, RingSpec, inject
    from spidr.synth.stress import KNOBS

    cfg = yaml.safe_load(Path(path).read_text())
    specs = [
        RingSpec(
            p,
            count=cfg["rings_per_pattern"],
            scenario=sc["name"],
            **{k: sc[k] for k in KNOBS if k in sc},
        )
        for sc in cfg["scenarios"]
        for p in PATTERNS
    ]
    inj, rings = inject(df, specs, seed=cfg.get("seed", 0), period=replay_from)
    a = replay_start(df, replay_from)
    if replay_start(inj, replay_from) != a or not inj["timestamp"][:a].equals(df["timestamp"][:a]):
        raise RuntimeError("injection moved transfers before the replay start")
    return inj, rings


def iter_messages(
    cfg: Settings, limit: int | None = None, inject: str | None = None, chunk: int = 20_000
) -> Iterator[dict]:
    """The replay as wire messages, built a chunk at a time (the test period is ~1M rows)."""
    from spidr.data.prepare import load_ibm_frame
    from spidr.stream.scorer import to_messages

    df = load_ibm_frame(cfg.data_root, cfg.variant)
    if inject:
        df, rings = injected_frame(df, inject, cfg.replay_from)
        print(f"planted {len(rings)} rings ({inject})", flush=True)
    a, b = replay_start(df, cfg.replay_from), replay_end(df)
    if limit:
        b = min(b, a + limit)
    for i in range(a, b, chunk):
        yield from to_messages(df[i : min(i + chunk, b)])


def wait_for_processor(redis_url: str, timeout_s: float = 1800) -> None:
    """Block until the processor has its state and is consuming (it sets spidr:ready)."""
    import redis

    r, t0 = redis.Redis.from_url(redis_url), time.time()
    print("waiting for the processor to warm up", flush=True)
    while not r.get("spidr:ready"):
        if time.time() - t0 > timeout_s:
            raise TimeoutError("processor never became ready")
        time.sleep(1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rate", type=float, help="transfers per second")
    ap.add_argument("--speed", type=float, help="multiple of stream time")
    ap.add_argument("--limit", type=int, help="stop after this many transfers")
    ap.add_argument("--no-wait", action="store_true", help="don't wait for the processor")
    ap.add_argument("--inject", help="ring config (stress-test format) to plant in the replay")
    args = ap.parse_args()
    if not (args.rate or args.speed):
        ap.error("give --rate or --speed")
    from confluent_kafka import Producer

    cfg = Settings.from_env()
    ensure_topics(cfg.bootstrap, cfg.topic_prefix)
    if cfg.redis_url and not args.no_wait:
        wait_for_processor(cfg.redis_url)
    prod = Producer({"bootstrap.servers": cfg.bootstrap, "linger.ms": 1, "acks": 1})
    print(f"replaying from the first {cfg.replay_from} transfer", flush=True)
    t0, n = time.time(), 0
    for m in paced(iter_messages(cfg, args.limit, args.inject), args.rate, args.speed):
        m["produced_at"] = time.time()
        prod.produce(
            cfg.topic("txns"), key=f"{m['from_bank']}:{m['from_account']}", value=json.dumps(m)
        )
        n += 1
        if n % 1000 == 0:
            prod.poll(0)
        if n % 50_000 == 0:
            print(f"  {n:,} sent ({n / (time.time() - t0):,.0f}/s)", flush=True)
    prod.flush()
    print(f"done: {n:,} transfers in {time.time() - t0:,.0f}s", flush=True)


if __name__ == "__main__":
    main()
