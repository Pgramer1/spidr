"""Online-vs-offline parity on real data (feature 07 acceptance).

    uv run --extra stream python -m spidr.stream.parity --n 10000            # in-process
    uv run --extra stream python -m spidr.stream.parity --n 10000 --topic    # live stack

Offline: the training pipeline's feature matrix (``feature_frame`` over the cached
graph-feature replay) scored by the bundle's booster. Online: either the scorer run
in-process over the first ``n`` replayed transfers (after warming on everything
before them), or the ``scores`` topic as the running processor wrote it (deduplicated
by ``txn_id``). Writes ``results/stream_parity.json``.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from spidr.data.prepare import feature_frame, load_graph_features, load_ibm_frame
from spidr.stream.bundle import Bundle
from spidr.stream.common import Settings, replay_start
from spidr.stream.scorer import OnlineScorer, to_messages


def offline_scores(cfg: Settings, bundle: Bundle, a: int, b: int) -> tuple[np.ndarray, np.ndarray]:
    df = load_ibm_frame(cfg.data_root, cfg.variant)
    graph = load_graph_features(df, cfg.variant, bundle.window_h)
    X = feature_frame(df[a:b], bundle.features, bundle.currencies, graph[a:b])
    X = X.to_numpy().astype(np.float32)
    return bundle.booster.inplace_predict(X), X


def inprocess(cfg: Settings, bundle: Bundle, n: int, batch: int) -> dict:
    df = load_ibm_frame(cfg.data_root, cfg.variant)
    a = replay_start(df, cfg.replay_from)
    s = OnlineScorer(bundle)
    t0 = time.perf_counter()
    s.warm(df[:a])
    warm_s = time.perf_counter() - t0
    msgs = to_messages(df[a : a + n])
    on, Xs = [], []
    for i in range(0, len(msgs), batch):
        p, x = s.score(msgs[i : i + batch])
        on.append(p)
        Xs.append(x)
    off, X_off = offline_scores(cfg, bundle, a, a + n)
    X_on = np.vstack(Xs)
    same_row = np.all((X_on == X_off) | (np.isnan(X_on) & np.isnan(X_off)), axis=1)
    return {
        "mode": "in-process",
        "warm_transfers": a,
        "warm_seconds": round(warm_s, 1),
        "rows_identical": int(same_row.sum()),
        **_compare(np.concatenate(on), off),
    }


def from_topic(cfg: Settings, bundle: Bundle, n: int) -> dict:
    from confluent_kafka import Consumer, TopicPartition

    c = Consumer({"bootstrap.servers": cfg.bootstrap, "group.id": f"parity-{time.time()}"})
    c.assign([TopicPartition(cfg.topic("scores"), 0, 0)])
    got: dict[int, float] = {}
    dupes, idle = 0, time.time()
    while len(got) < n and time.time() - idle < 30:
        for m in c.consume(1000, timeout=1.0):
            if m.error():
                continue
            p = json.loads(m.value())
            dupes += p["txn_id"] in got
            got[p["txn_id"]] = p["score"]
            idle = time.time()
    c.close()
    ids = np.array(sorted(got))[:n]
    off, _ = offline_scores(cfg, bundle, int(ids.min()), int(ids.max()) + 1)
    off = off[ids - ids.min()]
    return {"mode": "topic", "duplicates": dupes, **_compare(np.array([got[i] for i in ids]), off)}


def _compare(on: np.ndarray, off: np.ndarray) -> dict:
    d = np.abs(on - off)
    return {
        "n": int(len(on)),
        "max_abs_diff": float(d.max()),
        "mean_abs_diff": float(d.mean()),
        "n_diff_over_1e-6": int((d > 1e-6).sum()),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=10_000)
    ap.add_argument("--batch", type=int, default=256)
    ap.add_argument("--topic", action="store_true")
    args = ap.parse_args()
    cfg = Settings.from_env()
    bundle = Bundle.load(cfg.bundle)
    res = (
        from_topic(cfg, bundle, args.n)
        if args.topic
        else inprocess(cfg, bundle, args.n, args.batch)
    )
    print(json.dumps(res, indent=1))
    out = Path("results/stream_parity.json")
    prev = json.loads(out.read_text()) if out.exists() else {}
    out.write_text(json.dumps(prev | {res["mode"]: res}, indent=1))


if __name__ == "__main__":
    main()
