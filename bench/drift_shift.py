"""Replay HI-Small then LI-Small into a fresh HI-Small processor and record live PSI."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import redis
from confluent_kafka import Producer

from spidr.data.prepare import load_ibm_frame
from spidr.stream.common import Settings, replay_start
from spidr.stream.producer import paced, wait_for_processor
from spidr.stream.scorer import to_messages


def replay(cfg: Settings, rds, producer, messages: list[dict], rate: float) -> list[dict]:
    started = time.time()
    latest = started
    samples = []
    for i, message in enumerate(paced(messages, rate, None)):
        message["produced_at"] = time.time()
        producer.produce(cfg.topic("txns"), value=json.dumps(message))
        producer.poll(0)
        if i and i % 1000 == 0:
            raw = rds.get("spidr:drift")
            if raw:
                row = json.loads(raw)
                if row["updated"] > latest:
                    latest = row["updated"]
                    samples.append(
                        {
                            "seconds": round(time.time() - started, 2),
                            "features": row["features"],
                            "score_mean": row["score_mean"],
                            "alert_fraction": row["alert_fraction"],
                        }
                    )
    if producer.flush(30):
        raise RuntimeError("some transfers were not delivered to the broker")
    deadline = time.monotonic() + 30
    while rds.hget("spidr:stats", "last_txn_id") != str(messages[-1]["txn_id"]):
        if time.monotonic() > deadline:
            raise RuntimeError("processor did not finish scoring this segment")
        time.sleep(0.2)
    return samples


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rate", type=float, default=1500)
    parser.add_argument("--hi", type=int, default=30_000)
    parser.add_argument("--li", type=int, default=90_000)
    parser.add_argument("--out", type=Path, default=Path("results/drift_shift.json"))
    args = parser.parse_args()
    if args.rate <= 0 or args.hi <= 0 or args.li <= 0:
        parser.error("rate and segment sizes must be positive")

    cfg = Settings.from_env()
    if cfg.variant != "HI-Small" or cfg.replay_from != "test":
        raise SystemExit("the processor must be configured for HI-Small test replay")
    hi = load_ibm_frame(cfg.data_root, cfg.variant)
    li = load_ibm_frame(cfg.data_root, "LI-Small")
    hi_start = replay_start(hi, "test")
    li_start = replay_start(li, "test")
    hi_messages = to_messages(hi[hi_start : hi_start + args.hi])
    li_messages = to_messages(li[li_start : li_start + args.li])
    if len(hi_messages) != args.hi or len(li_messages) != args.li:
        raise SystemExit("requested segment exceeds available data")
    # The variants are independent. Continue the live clock and keep their accounts disjoint.
    last_hi = hi_messages[-1]
    shift = last_hi["ts"] + 60 - li_messages[0]["ts"]
    for i, message in enumerate(li_messages, start=last_hi["txn_id"] + 1):
        message["txn_id"] = i
        message["ts"] += shift
        message["from_account"] = f"LI-{message['from_account']}"
        message["to_account"] = f"LI-{message['to_account']}"

    wait_for_processor(cfg.redis_url, timeout_s=120)
    rds = redis.Redis.from_url(cfg.redis_url, decode_responses=True)
    if rds.hget("spidr:stats", "last_txn_id") != str(hi_start - 1):
        raise SystemExit("the processor is not at the start of a fresh test replay")
    producer = Producer({"bootstrap.servers": cfg.bootstrap, "linger.ms": 1, "acks": 1})
    baseline = replay(cfg, rds, producer, hi_messages, args.rate)
    if not baseline:
        raise RuntimeError("the HI segment yielded no monitoring sample")
    shifted = replay(cfg, rds, producer, li_messages, args.rate)
    if not shifted:
        raise RuntimeError("the LI segment yielded no monitoring sample")
    result = {
        "rate": args.rate,
        "hi_transfers": len(hi_messages),
        "li_transfers": len(li_messages),
        "hi": baseline,
        "li": shifted,
    }
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    initially_drifting = {f["name"] for f in baseline[-1]["features"] if f["status"] == "drift"}
    first = None
    for row in shifted:
        changed = [
            f
            for f in row["features"]
            if f["status"] == "drift" and f["name"] not in initially_drifting
        ]
        if changed:
            first = {"seconds": row["seconds"], "features": changed}
            break
    print(
        json.dumps({"initially_drifting": sorted(initially_drifting), "new_drift": first}, indent=2)
    )


if __name__ == "__main__":
    main()
