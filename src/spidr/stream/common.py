"""Settings, topics and replay bounds shared by the producer, processor and bench.

Every setting comes from an ``SPIDR_*`` environment variable (docker-compose sets them;
defaults suit a host run against the compose stack's external listener).
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, fields

import polars as pl

# txns has ONE partition on purpose: GraphState needs transfers in global
# (timestamp, txn_id) order, and cross-account features rule out sharding the graph by
# account. The key (source account) is kept for downstream consumers.
TOPICS = {"txns": 1, "scores": 1, "alerts": 1, "ring_alerts": 1}


@dataclass(frozen=True)
class Settings:
    bootstrap: str = "localhost:19092"
    redis_url: str = "redis://localhost:6379/0"
    data_root: str = "data/raw/ibm_aml"
    variant: str = "HI-Small"
    replay_from: str = "test"  # split whose first transfer starts the replay
    bundle: str = "data/models/r1"
    snapshot_dir: str = "data/snapshots"
    snapshot_every_s: float = 120.0
    batch_max: int = 256  # 1 = score each message on its own
    batch_wait_ms: float = 20.0
    alert_tag: str = "0.1%"  # which validation threshold raises an alert
    topic_prefix: str = ""  # isolates test runs from a live stack on the same broker
    drift_window: int = 10_000
    drift_every_s: float = 5.0
    drift_warn_at: float = 0.10
    drift_at: float = 0.25

    def topic(self, name: str) -> str:
        return self.topic_prefix + name

    @classmethod
    def from_env(cls) -> Settings:
        kw = {}
        for f in fields(cls):
            v = os.environ.get(f"SPIDR_{f.name.upper()}")
            if v is not None:
                kw[f.name] = type(getattr(cls, f.name))(v) if f.type != "str" else v
        return cls(**kw)


def replay_start(df: pl.DataFrame, split: str) -> int:
    """Row index (= txn_id) of the first transfer of ``split`` in a training-schema frame."""
    idx = (df["split"] == split).arg_true()
    if idx.len() == 0:
        raise ValueError(f"no {split!r} transfers")
    return int(idx[0])


def replay_end(df: pl.DataFrame) -> int:
    """One past the last evaluated transfer: the low-volume simulation tail is left out."""
    idx = (df["split"] != "tail").arg_true()
    return int(idx[-1]) + 1


def ensure_topics(bootstrap: str, prefix: str = "", timeout_s: float = 60.0) -> None:
    """Create the topics if missing, retrying while the broker comes up."""
    from confluent_kafka.admin import AdminClient, NewTopic

    admin = AdminClient({"bootstrap.servers": bootstrap})
    deadline = time.time() + timeout_s
    while True:
        try:
            have = admin.list_topics(timeout=5).topics
            break
        except Exception:
            if time.time() > deadline:
                raise
            time.sleep(1)
    new = [NewTopic(prefix + t, num_partitions=p, replication_factor=1) for t, p in TOPICS.items()]
    new = [t for t in new if t.topic not in have]
    for _, fut in admin.create_topics(new).items() if new else []:
        try:
            fut.result()
        except Exception as e:  # created concurrently by another service
            if "TOPIC_ALREADY_EXISTS" not in str(e):
                raise
