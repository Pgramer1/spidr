"""Ring-level recall, precision and latency of the live Tier-2 ring alerts.

    uv run --extra stream python -m spidr.stream.ring_eval \
        --inject experiments/configs/demo_rings.yaml

Reads every ``ring_alerts`` message of a finished demo run (the replay of
``SPIDR_REPLAY_FROM`` with the config's rings planted) and rebuilds the ground truth
the same seeded way the producer did.

* **Recall** (per scenario, and for native AMLworld attempts that start in the replay):
  a laundering attempt is caught when one ring alert holds >= 2 of its laundering
  transfers (k = 2 as in the stress test; k = 1 for 1-transfer attempts). Time to
  detection is in stream hours from the attempt's first transfer.
* **Precision**: share of rings (final state per ring id) whose transfers are mostly
  laundering, and share that hold >= 2 transfers of some attempt.
* **Tier-2 latency**: wall time from the triggering alert's score to the ring alert.
* **Pattern guess**: for caught attempts, guess == true pattern, at first detection and
  in the last ring alert that holds the attempt.

Writes ``results/ring_eval.json``.
"""

from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import polars as pl

from spidr.data.prepare import load_ibm_frame
from spidr.stream.common import Settings, replay_end, replay_start
from spidr.stream.producer import injected_frame


def read_ring_alerts(cfg: Settings, idle_s: float = 10) -> list[dict]:
    from confluent_kafka import Consumer, TopicPartition

    c = Consumer({"bootstrap.servers": cfg.bootstrap, "group.id": f"ring-eval-{time.time()}"})
    c.assign([TopicPartition(cfg.topic("ring_alerts"), 0, 0)])
    out, last = [], time.time()
    while time.time() - last < idle_s:
        for m in c.consume(1000, timeout=1.0):
            if not m.error():
                out.append(json.loads(m.value()))
                last = time.time()
    c.close()
    return out


def attempts_in(df: pl.DataFrame, a: int, b: int) -> pl.DataFrame:
    """Laundering attempts whose first transfer lies in rows [a, b), with their size."""
    part = df[a:b].filter(pl.col("attempt_id").is_not_null() & (pl.col("is_laundering") == 1))
    first = (
        df.filter(pl.col("attempt_id").is_not_null())
        .group_by("attempt_id")
        .agg(pl.col("txn_id").min().alias("first_txn"))
    )
    return (
        part.group_by("attempt_id")
        .agg(
            pl.col("pattern").first(),
            pl.len().alias("n"),
            pl.col("timestamp").min().dt.epoch("s").alias("start_ts"),
        )
        .join(first, on="attempt_id")
        .filter(pl.col("first_txn") >= a)
    )


def evaluate(alerts: list[dict], df: pl.DataFrame, rings: list, a: int, b: int) -> dict:
    scenario = {r.attempt_id: r.scenario for r in rings}
    truth = attempts_in(df, a, b).with_columns(
        scenario=pl.col("attempt_id").replace_strict(
            scenario, default="native", return_dtype=pl.Utf8
        )
    )
    # earliest ring alert holding >= k transfers of each attempt
    first_hit: dict[int, dict] = {}
    last_hit: dict[int, dict] = {}  # the ring as it finally looked
    k_of = dict(
        zip(
            truth["attempt_id"].to_list(),
            np.minimum(2, truth["n"].to_numpy()).tolist(),
            strict=True,
        )
    )
    for r in sorted(alerts, key=lambda r: r["detected_at"]):
        for aid, cnt in r["truth_attempts"].items():
            aid = int(aid)
            if aid in k_of and cnt >= k_of[aid]:
                first_hit.setdefault(aid, r)
                last_hit[aid] = r
    rows = []
    for t in truth.iter_rows(named=True):
        h = first_hit.get(t["attempt_id"])
        rows.append(
            {
                "scenario": t["scenario"],
                "pattern": t["pattern"],
                "caught": h is not None,
                "ttd_h": (h["detected_ts"] - t["start_ts"]) / 3600 if h else None,
                "guess_ok": (h["pattern_guess"] == t["pattern"]) if h else None,
                "final_guess_ok": (last_hit[t["attempt_id"]]["pattern_guess"] == t["pattern"])
                if h
                else None,
            }
        )
    by = defaultdict(list)
    for r in rows:
        by[r["scenario"]].append(r)
    recall = {
        s: {
            "attempts": len(v),
            "recall": float(np.mean([r["caught"] for r in v])),
            "median_ttd_h": float(np.median([r["ttd_h"] for r in v if r["caught"]]))
            if any(r["caught"] for r in v)
            else None,
            "pattern_guess_accuracy": float(np.mean([r["guess_ok"] for r in v if r["caught"]]))
            if any(r["caught"] for r in v)
            else None,
            "final_pattern_guess_accuracy": float(
                np.mean([r["final_guess_ok"] for r in v if r["caught"]])
            )
            if any(r["caught"] for r in v)
            else None,
        }
        for s, v in sorted(by.items())
    }
    final = {}
    for r in alerts:  # last emission per ring id = its final state
        if r["ring_id"] not in final or r["detected_at"] >= final[r["ring_id"]]["detected_at"]:
            final[r["ring_id"]] = r
    fin = list(final.values())
    lat = [
        1000 * (r["detected_at"] - r["trigger_scored_at"]) for r in alerts if r["trigger_scored_at"]
    ]
    return {
        "ring_alerts": len(alerts),
        "rings": len(fin),
        "precision_mostly_laundering": float(
            np.mean([(r["truth_laundering_share"] or 0) >= 0.5 for r in fin])
        )
        if fin
        else None,
        "precision_holds_an_attempt": float(
            np.mean([max(r["truth_attempts"].values(), default=0) >= 2 for r in fin])
        )
        if fin
        else None,
        "median_ring_accounts": float(np.median([len(r["accounts"]) for r in fin]))
        if fin
        else None,
        "tier2_latency_ms": {
            "p50": float(np.percentile(lat, 50)),
            "p95": float(np.percentile(lat, 95)),
            "max": float(np.max(lat)),
        }
        if lat
        else None,
        "recall": recall,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--inject", required=True, help="the ring config the producer planted")
    ap.add_argument("--label", default="")
    args = ap.parse_args()
    cfg = Settings.from_env()
    df = load_ibm_frame(cfg.data_root, cfg.variant)
    df, rings = injected_frame(df, args.inject, cfg.replay_from)
    a, b = replay_start(df, cfg.replay_from), replay_end(df)
    alerts = read_ring_alerts(cfg)
    res = {"label": args.label, "inject": args.inject, **evaluate(alerts, df, rings, a, b)}
    print(json.dumps(res, indent=1))
    out = Path("results/ring_eval.json")
    prev = json.loads(out.read_text()) if out.exists() else []
    out.write_text(json.dumps([*prev, res], indent=1))


if __name__ == "__main__":
    main()
