import itertools

import pytest

from spidr.stream import rings as R

_ids = itertools.count()


def E(src, dst, ts=0, score=0.9, amount=100.0):
    return R.Edge(next(_ids), ts, src, dst, amount, score)


def shape_of(pairs):
    return R.describe([E(a, b) for a, b in pairs])


@pytest.mark.parametrize(
    "pairs, pattern",
    [
        ([("a", "b"), ("b", "c"), ("c", "d"), ("d", "a")], "CYCLE"),
        ([("h", "x"), ("h", "y"), ("h", "z"), ("h", "w")], "FAN-OUT"),
        ([("x", "h"), ("y", "h"), ("z", "h")], "FAN-IN"),
        (
            [("s", "m1"), ("s", "m2"), ("s", "m3"), ("m1", "t"), ("m2", "t"), ("m3", "t")],
            "SCATTER-GATHER",
        ),
        ([("x", "h"), ("y", "h"), ("h", "p"), ("h", "q")], "GATHER-SCATTER"),
        ([("a1", "b1"), ("a1", "b2"), ("a2", "b1"), ("a2", "b2")], "BIPARTITE"),
        ([("a1", "m1"), ("a2", "m2"), ("m1", "b1"), ("m2", "b2"), ("m1", "b2")], "STACK"),
        ([("a", "b"), ("b", "c")], "STACK"),  # one layering chain of a STACK
        ([("a", "b"), ("b", "c"), ("b", "d"), ("e", "c")], "RANDOM"),
    ],
)
def test_pattern_guess(pairs, pattern):
    assert shape_of(pairs).pattern_guess == pattern


def test_cycles_found_once_each_and_bounded():
    s = shape_of([("a", "b"), ("b", "a"), ("b", "c"), ("c", "a"), ("x", "x")])
    assert sorted(map(sorted, s.cycles)) == [["a", "b"], ["a", "b", "c"]]  # no self loop
    ring7 = [(f"n{i}", f"n{(i + 1) % 7}") for i in range(7)]
    assert R.simple_cycles([E(a, b) for a, b in ring7]) == []  # longer than 6
    assert len(R.simple_cycles([E(a, b) for a, b in ring7], max_len=7)) == 1


def test_cycle_search_is_bounded_on_dense_components(monkeypatch):
    nodes = [f"n{i:02}" for i in range(12)]
    dense = [E(a, b) for a in nodes for b in nodes if a != b]
    full = R.simple_cycles(dense, max_len=4)
    monkeypatch.setattr(R, "CYCLE_STEP_BUDGET", 500)
    cut = R.simple_cycles(dense, max_len=4)
    assert 0 < len(cut) <= 500 < len(full)
    assert cut == R.simple_cycles(list(reversed(dense)), max_len=4)  # repeatable


def test_hubs_and_score():
    s = R.describe(
        [E("h", c, score=sc) for c, sc in zip("xyzw", [0.9, 0.8, 0.7, 0.1], strict=True)]
    )
    assert s.fan_out_hubs == ["h"] and s.fan_in_hubs == []
    assert s.score == pytest.approx(0.8)  # mean of the top 3 edge scores
    assert s.accounts == ["h", "w", "x", "y", "z"]


def test_candidate_is_the_weak_component_and_bounded(monkeypatch):
    g = R.RingGraph(window=3600)
    for e in [E("a", "b"), E("c", "b"), E("c", "d"), E("x", "y")]:  # a-b-c-d and x-y
        g.add(e)
    assert {e.src for e in R.candidate(g, "d")} | {e.dst for e in R.candidate(g, "d")} == set(
        "abcd"
    )
    monkeypatch.setattr(R, "NODE_BUDGET", 3)
    star = R.RingGraph(window=3600)
    for i in range(10):
        star.add(E(f"s{i}", f"s{i + 1}"))
    accts = {a for e in R.candidate(star, "s0") for a in (e.src, e.dst)}
    assert len(accts) <= 4  # budget of 3 expanded accounts (+ the frontier's far ends)


def test_graph_window_evicts_and_caps():
    g = R.RingGraph(window=100, per_account_cap=2)
    g.add(E("a", "b", ts=0))
    g.add(E("a", "c", ts=50))
    g.add(E("a", "d", ts=60))  # a already has 2 out-edges: dropped
    assert len(g) == 2
    g.add(E("q", "r", ts=151))  # the ts=0 and ts=50 edges fall out (< 151 - 100)
    assert len(g) == 1 and "a" not in g.out and "b" not in g.inn


def test_tracker_extends_and_merges_rings():
    t = R.RingTracker(ttl=1000)
    r1 = t.update(shape_of([("a", "b"), ("b", "c")]), now=10)
    r2 = t.update(shape_of([("x", "y"), ("y", "z")]), now=20)
    assert r1.ring_id != r2.ring_id
    r1b = t.update(shape_of([("c", "d")]), now=30)  # touches ring 1: extends it
    assert r1b.ring_id == r1.ring_id and r1b.accounts == set("abcd")
    m = t.update(shape_of([("d", "x")]), now=40)  # bridges both: older id survives
    assert m.ring_id == r1.ring_id and m.merged_from == [r2.ring_id]
    assert set(t.rings) == {r1.ring_id} and t.by_account["z"] == r1.ring_id
    assert t.expire(now=2000) == [r1.ring_id] and not t.by_account


def _score(txn, ts, src, dst, score, lab=0, att=-1):
    return {
        "txn_id": txn,
        "ts": ts,
        "src": src,
        "dst": dst,
        "amount_usd": 9000.0,
        "score": score,
        "is_laundering": lab,
        "attempt_id": att,
        "scored_at": 1.0,
    }


def test_detector_emits_grows_and_ignores_low_scores():
    from spidr.stream.ring_detector import RingDetector

    det = RingDetector(edge_threshold=0.5, alert_threshold=0.9, window_s=3600)
    det.add(_score(1, 0, "x", "h", 0.95, 1, 7))
    det.add(_score(2, 60, "y", "h", 0.6, 1, 7))  # suspicious, not an alert
    det.add(_score(3, 90, "q", "r", 0.1))  # below the edge threshold: never stored
    assert det.flush() == []  # one alert only so far
    det.add(_score(4, 120, "z", "h", 0.97, 1, 7))
    (r,) = det.flush()
    assert r["pattern_guess"] == "FAN-IN" and r["accounts"] == ["h", "x", "y", "z"]
    assert r["n_alerts"] == 2 and r["truth_attempts"] == {7: 3} and r["truth_laundering_share"] == 1
    assert det.flush() == []  # nothing new
    det.add(_score(5, 200, "w", "h", 0.99, 0))
    (r2,) = det.flush()
    assert r2["ring_id"] == r["ring_id"] and len(r2["txn_ids"]) == 4
    assert 3 not in r2["txn_ids"] and r2["truth_laundering_share"] == 0.75
    det.add(_score(6, 10_000, "a", "b", 0.2))  # time moves past the window
    det.flush()
    assert det.expired == [r["ring_id"]] and len(det.graph) == 0
