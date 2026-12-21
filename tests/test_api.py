"""API endpoints against fake topic data and a fixture graph replica (no Kafka, no Redis)."""

import json

import numpy as np
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from test_stream import FEATS, _write  # noqa: E402

from spidr.data.prepare import compute_graph_features, load_ibm_frame  # noqa: E402
from spidr.serve.api import create_app  # noqa: E402
from spidr.serve.state import Feed, GraphReplica  # noqa: E402
from spidr.stream.bundle import build_from_frame  # noqa: E402
from spidr.stream.common import Settings  # noqa: E402
from spidr.stream.scorer import OnlineScorer, to_messages  # noqa: E402


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    root = tmp_path_factory.mktemp("api")
    _write(root)
    df = load_ibm_frame(root, "TEST", cache_dir=root / "features")
    graph = compute_graph_features(df, 24)
    bundle = build_from_frame(df, graph, {"features": FEATS, "params": {"num_boost_round": 40}})
    start = int(0.9 * df.height)
    s = OnlineScorer(bundle)
    s.warm(df[:start])
    return df, bundle, s, start


def _payload(m, score, bundle):
    return {
        "txn_id": m["txn_id"],
        "ts": m["ts"],
        "src": f"{m['from_bank']}:{m['from_account']}",
        "dst": f"{m['to_bank']}:{m['to_account']}",
        "amount_usd": m["amount_paid"] / bundle.usd_rates[m["payment_currency"]],
        "format": m["payment_format"],
        "score": score,
        "produced_at": 100.0,
        "scored_at": 100.02,
    }


@pytest.fixture
def client(world):
    df, bundle, scorer, start = world
    feed, replica = Feed(), GraphReplica(bundle)
    replica.load(scorer)
    msgs = to_messages(df[start - 50 : start])  # already folded into the replica
    pay = [_payload(m, 0.1 + 0.8 * (i % 10 == 0), bundle) for i, m in enumerate(msgs)]
    feed.add_scores(pay)
    for p in pay:
        if p["score"] > 0.5:
            feed.add_alert(p | {"threshold": 0.5, "top_features": [], "alert": True})
    edges = [
        {
            "txn_id": p["txn_id"],
            "ts": p["ts"],
            "src": p["src"],
            "dst": p["dst"],
            "amount_usd": p["amount_usd"],
            "score": p["score"],
        }
        for p in pay[:3]
    ]
    feed.add_ring(
        {
            "ring_id": 7,
            "accounts": sorted({e["src"] for e in edges} | {e["dst"] for e in edges}),
            "txn_ids": [e["txn_id"] for e in edges],
            "edges": edges,
            "ring_score": 0.9,
            "pattern_guess": "RANDOM",
            "cycles": [],
            "fan_in_hubs": [],
            "fan_out_hubs": [],
            "n_alerts": 2,
            "merged_from": [],
            "first_seen": edges[0]["ts"],
            "detected_ts": edges[0]["ts"] + 7200,
            "truth_attempts": {5: 2},
        }
    )
    feed.tick(1.0, replica.n_edges())
    app = create_app(Settings(redis_url=""), feed, replica, start_background=False)
    with TestClient(app) as c:
        yield c, pay, replica, msgs


def test_health_stats_and_metrics(client):
    c, pay, replica, _ = client
    assert c.get("/health").json() == {
        "status": "ok",
        "replica_ready": True,
        "replica_txn_id": replica.scorer.last_txn_id,
    }
    s = c.get("/api/stats").json()
    assert s["processed"] == 50 and s["alerts"] == 5 and s["throughput"] == 50
    assert s["p50_ms"] == pytest.approx(20, abs=0.01) and s["graph_edges"] > 0
    assert len(c.get("/api/stats/history").json()) == 1
    m = c.get("/metrics").text
    assert "spidr_scored_total 50" in m and 'spidr_latency_ms{quantile="95"}' in m


def test_alerts_list_and_detail(client):
    c, pay, *_ = client
    lst = c.get("/api/alerts?limit=3").json()
    alerts = [p for p in pay if p["score"] > 0.5]
    assert [a["txn_id"] for a in lst] == [a["txn_id"] for a in alerts[::-1][:3]]  # newest first
    d = c.get(f"/api/alerts/{alerts[0]['txn_id']}").json()
    assert d["threshold"] == 0.5 and d["src"] == alerts[0]["src"]
    assert c.get("/api/alerts/123456789").status_code == 404


def test_rings(client):
    c, pay, *_ = client
    (r,) = c.get("/api/rings").json()
    assert r["ring_id"] == 7 and r["n_transfers"] == 3 and r["ttd_h"] == pytest.approx(2.0)
    d = c.get("/api/rings/7").json()
    assert len(d["edges"]) == 3 and d["truth_attempts"] == {"5": 2}
    assert c.get("/api/rings/8").status_code == 404
    feed = c.app.state.feed  # an update keeps the first detection; a merge keeps the earliest
    grown = d | {"detected_ts": d["detected_ts"] + 3600, "txn_ids": d["txn_ids"], "n_alerts": 3}
    feed.add_ring({k: v for k, v in grown.items() if k not in ("ttd_h", "first_detected_ts")})
    assert c.get("/api/rings/7").json()["ttd_h"] == pytest.approx(2.0)
    feed.add_ring(
        {k: v for k, v in grown.items() if k not in ("ttd_h", "first_detected_ts")}
        | {"ring_id": 9, "merged_from": [7], "detected_ts": d["detected_ts"] + 7200}
    )
    (r,) = c.get("/api/rings").json()
    assert r["ring_id"] == 9 and r["ttd_h"] == pytest.approx(2.0)


def test_neighborhood_comes_from_the_window_graph(client):
    c, pay, replica, _ = client
    acct = pay[0]["src"]
    nb = c.get(f"/api/accounts/{acct}/neighborhood?hops=2").json()
    ids = {n["id"] for n in nb["nodes"]}
    assert acct in ids and [n for n in nb["nodes"] if n["center"]][0]["id"] == acct
    assert all(e["src"] in ids and e["dst"] in ids for e in nb["edges"])
    u = replica.scorer.ids[acct]  # every out-edge of the centre in the window is shown
    out = replica.scorer.state.out_cp.get(u, {})
    shown = {(e["src"], e["dst"]): e["count"] for e in nb["edges"] if e["src"] == acct}
    if len(out) <= 12:
        assert shown == {(acct, replica.scorer.keys[v]): n for v, n in out.items()}
    assert any(e["flagged"] for e in nb["edges"]) == (
        (pay[0]["src"], pay[0]["dst"]) in {(e["src"], e["dst"]) for e in nb["edges"]}
    )
    lone = c.get("/api/accounts/999:NOPE/neighborhood").json()
    assert lone["nodes"] == [{"id": "999:NOPE", "last_score": None, "alerts": 0, "center": True}]


def test_score_is_deterministic_fast_and_leaves_the_graph_alone(client, world):
    c, pay, replica, msgs = client
    df, bundle, *_ = world
    st = replica.scorer.state
    before = (st.n_edges(), st.now, replica.scorer.last_txn_id, len(replica.scorer.ids))
    body = {
        k: msgs[-1][k]
        for k in (
            "ts",
            "from_bank",
            "from_account",
            "to_bank",
            "to_account",
            "amount_paid",
            "payment_currency",
            "amount_received",
            "receiving_currency",
            "payment_format",
        )
    }
    r1, r2 = c.post("/api/score", json=body).json(), c.post("/api/score", json=body).json()
    assert r1["score"] == r2["score"] and len(r1["top_features"]) == 5
    assert r1["alert"] == (r1["score"] > bundle.thresholds["0.1%"])
    assert (st.n_edges(), st.now, replica.scorer.last_txn_id, len(replica.scorer.ids)) == before
    times = [c.post("/api/score", json=body).json()["elapsed_ms"] for _ in range(30)]
    assert np.percentile(times, 95) < 50  # the 20 ms target is checked on real data
    bad = c.post("/api/score", json=body | {"payment_currency": "Doubloon"})
    assert bad.status_code == 422


def test_score_waits_for_the_replica(world):
    _, bundle, *_ = world
    app = create_app(Settings(redis_url=""), Feed(), GraphReplica(bundle), start_background=False)
    with TestClient(app) as c:
        assert c.get("/health").json()["replica_ready"] is False
        assert c.post("/api/score", json={}).status_code == 422  # schema first
        assert c.get("/api/accounts/x/neighborhood").status_code == 503


def test_stream_sends_stats_then_live_events(client):
    c, pay, *_ = client
    feed = c.app.state.feed
    with c.stream("GET", "/api/stream") as r:
        lines = r.iter_lines()
        assert next(lines) == "event: stats"
        assert json.loads(next(lines).removeprefix("data: "))["processed"] == 50
        next(lines)  # blank separator
        feed.add_alert(pay[1] | {"threshold": 0.5, "top_features": [], "score": 0.99})
        assert next(lines) == "event: alert"
        assert json.loads(next(lines).removeprefix("data: "))["txn_id"] == pay[1]["txn_id"]


def test_drift_unavailable_without_redis(client):
    c, *_ = client
    assert c.get("/api/drift").json() == {
        "available": False,
        "window": None,
        "features": [],
        "updated": None,
        "score_mean": None,
        "alert_fraction": None,
        "score_bins": [],
        "warn_at": None,
        "drift_at": None,
    }


def test_drift_exposes_the_processor_report_and_gauges(world):
    _, bundle, *_ = world
    report = {
        "available": True,
        "window": 10_000,
        "features": [{"name": "score", "psi": 0.33, "status": "drift"}],
        "updated": 123.0,
        "score_mean": 0.06,
        "alert_fraction": 0.03,
        "score_bins": [{"upper": None, "reference_share": 0.1, "window_share": 0.3}],
        "warn_at": 0.1,
        "drift_at": 0.25,
    }
    app = create_app(
        Settings(),
        Feed(),
        GraphReplica(bundle),
        start_background=False,
        redis_client={"spidr:drift": json.dumps(report)},
    )
    with TestClient(app) as client:
        assert client.get("/api/drift").json() == report
        assert 'spidr_psi{feature="score"} 0.33' in client.get("/metrics").text
