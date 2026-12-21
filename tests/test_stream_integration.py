"""Processor against a real broker (needs the compose stack's Redpanda on localhost:19092).

docker compose up -d redpanda
uv run --extra stream pytest -m slow tests/test_stream_integration.py
"""

import json
import os
import subprocess
import sys
import threading
import time
import uuid

import numpy as np
import pytest
from test_stream import FEATS, _write

from spidr.data.prepare import compute_graph_features, feature_frame, load_ibm_frame
from spidr.stream.bundle import build_from_frame
from spidr.stream.common import replay_start
from spidr.stream.scorer import to_messages

pytestmark = pytest.mark.slow
BOOTSTRAP = os.environ.get("SPIDR_BOOTSTRAP", "localhost:19092")


def _broker_up() -> bool:
    try:
        from confluent_kafka.admin import AdminClient

        AdminClient({"bootstrap.servers": BOOTSTRAP}).list_topics(timeout=3)
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _broker_up(), reason=f"no Kafka broker at {BOOTSTRAP}")
def test_processor_scores_1k_transfers_like_offline(tmp_path):
    from confluent_kafka import Consumer, Producer, TopicPartition
    from confluent_kafka.admin import AdminClient

    root = tmp_path / "raw"
    root.mkdir()
    _write(root, n=6000)
    df = load_ibm_frame(root, "TEST", cache_dir=tmp_path / "data/features")
    graph = compute_graph_features(df, 24)
    bundle = build_from_frame(df, graph, {"features": FEATS, "params": {"num_boost_round": 40}})
    bundle.save(tmp_path / "bundle")
    a = replay_start(df, "test")
    msgs = to_messages(df[a : a + 1000])
    assert len(msgs) == 1000
    X = feature_frame(df[a : a + 1000], FEATS, bundle.currencies, graph[a : a + 1000])
    offline = bundle.booster.inplace_predict(X.to_numpy().astype(np.float32))

    prefix = f"test-{uuid.uuid4().hex[:8]}-"
    env = os.environ | {
        "SPIDR_BOOTSTRAP": BOOTSTRAP,
        "SPIDR_REDIS_URL": "",
        "SPIDR_DATA_ROOT": str(root),
        "SPIDR_VARIANT": "TEST",
        "SPIDR_BUNDLE": str(tmp_path / "bundle"),
        "SPIDR_SNAPSHOT_DIR": str(tmp_path / "snap"),
        "SPIDR_TOPIC_PREFIX": prefix,
        "SPIDR_ALERT_TAG": "1%",
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "spidr.stream.processor"],
        cwd=tmp_path,  # its frame cache (data/features) is the one built above
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    ready, log = threading.Event(), []

    def watch():
        for line in proc.stdout:
            log.append(line)
            if line.startswith("processing"):
                ready.set()

    threading.Thread(target=watch, daemon=True).start()
    try:
        assert ready.wait(120), "".join(log)
        prod = Producer({"bootstrap.servers": BOOTSTRAP})
        for m in msgs:
            prod.produce(prefix + "txns", value=json.dumps(m | {"produced_at": time.time()}))
        prod.flush()

        got: dict[str, dict[int, dict]] = {"scores": {}, "alerts": {}}
        c = Consumer({"bootstrap.servers": BOOTSTRAP, "group.id": prefix})
        c.assign([TopicPartition(prefix + t, 0, 0) for t in got])
        deadline = time.time() + 60
        while len(got["scores"]) < 1000 and time.time() < deadline:
            for m in c.consume(500, timeout=0.5):
                if not m.error():
                    p = json.loads(m.value())
                    got[m.topic().removeprefix(prefix)][p["txn_id"]] = p
        time.sleep(1)  # alerts are published right after their scores
        for m in c.consume(500, timeout=1.0):
            if not m.error():
                p = json.loads(m.value())
                got[m.topic().removeprefix(prefix)][p["txn_id"]] = p
        c.close()
    finally:
        proc.terminate()
        proc.wait(30)
        AdminClient({"bootstrap.servers": BOOTSTRAP}).delete_topics(
            [prefix + t for t in ("txns", "scores", "alerts", "ring_alerts")]
        )

    ids = [m["txn_id"] for m in msgs]
    assert sorted(got["scores"]) == ids, "".join(log[-20:])
    online = np.array([got["scores"][i]["score"] for i in ids])
    np.testing.assert_allclose(online, offline, rtol=1e-5, atol=1e-7)
    expect = {i for i, s in zip(ids, offline, strict=True) if s > bundle.thresholds["1%"]}
    assert expect and set(got["alerts"]) == expect
    a0 = next(iter(got["alerts"].values()))
    assert len(a0["top_features"]) == 5 and a0["threshold"] == bundle.thresholds["1%"]
