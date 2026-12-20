"""The online engine must match a brute-force recomputation from the raw edge list."""

import math

import numpy as np
import pytest

from spidr.features.graph_state import GraphState
from spidr.features.online import CYCLE_MAX_HOPS, FEATURES, GROUPS, process, replay

DAY = 86400
WINDOW = 2 * DAY


def _stream(n=500, n_acc=30, max_gap=1500, seed=0):
    rng = np.random.default_rng(seed)
    ts = np.cumsum(rng.integers(0, max_gap, size=n)).astype(np.int64)
    src = rng.integers(0, n_acc, size=n)
    dst = rng.integers(0, n_acc, size=n)
    amt = rng.lognormal(5, 1.5, size=n).round(2)
    return ts, src, dst, amt


def _reference(ts, src, dst, amt, i, window=WINDOW):
    """Every feature for event i, recomputed naively from events 0..i-1."""
    t, u, v, a = int(ts[i]), int(src[i]), int(dst[i]), float(amt[i])

    def edges(win):
        return [
            (int(ts[j]), int(src[j]), int(dst[j]), float(amt[j]))
            for j in range(i)
            if ts[j] >= t - win
        ]

    E, E1, E24 = edges(window), edges(3600), edges(DAY)

    def cnt(es, acc, out):
        return sum(1 for e in es if e[1 if out else 2] == acc)

    def tot(es, acc, out):
        return sum(e[3] for e in es if e[1 if out else 2] == acc)

    def cps(acc, out):
        return {e[2] if out else e[1] for e in E if e[1 if out else 2] == acc}

    def since(acc, out):
        times = [e[0] for e in E if e[1 if out else 2] == acc]
        return t - max(times) if times else window

    u_out_cnt, u_out_sum = cnt(E, u, True), tot(E, u, True)
    u_in_sum, v_in_sum = tot(E, u, False), tot(E, v, False)
    v_out_sum = tot(E, v, True)

    # shortest directed path v -> u (<= CYCLE_MAX_HOPS hops) over window edges
    cyc = 0
    if u != v:
        adj: dict[int, set[int]] = {}
        for _, x, y, _ in E:
            adj.setdefault(x, set()).add(y)
        frontier, seen = {v}, {v}
        for hops in range(1, CYCLE_MAX_HOPS + 1):
            nxt = set()
            for x in frontier:
                for y in adj.get(x, ()):
                    if y == u:
                        cyc = hops + 1
                    elif y not in seen:
                        seen.add(y)
                        nxt.add(y)
            if cyc:
                break
            frontier = nxt

    log = math.log1p
    vals = {
        "u_out_cnt_1h": cnt(E1, u, True),
        "u_out_cnt_24h": cnt(E24, u, True),
        "u_out_cnt_w": u_out_cnt,
        "v_in_cnt_1h": cnt(E1, v, False),
        "v_in_cnt_24h": cnt(E24, v, False),
        "v_in_cnt_w": cnt(E, v, False),
        "u_secs_since_out": since(u, True),
        "u_secs_since_in": since(u, False),
        "v_secs_since_in": since(v, False),
        "u_out_sum_w": log(u_out_sum),
        "u_in_sum_w": log(u_in_sum),
        "v_in_sum_w": log(v_in_sum),
        "v_out_sum_w": log(v_out_sum),
        "u_out_sum_24h": log(tot(E24, u, True)),
        "v_in_sum_24h": log(tot(E24, v, False)),
        "u_amt_rel": a / (u_out_sum / u_out_cnt) if u_out_cnt else float("nan"),
        "u_passthrough": u_in_sum / (u_out_sum + a),
        "v_passthrough": v_out_sum / (v_in_sum + a),
        "u_out_uniq": len(cps(u, True)),
        "u_in_uniq": len(cps(u, False)),
        "v_in_uniq": len(cps(v, False)),
        "v_out_uniq": len(cps(v, True)),
        "u_in_cnt_w": cnt(E, u, False),
        "v_out_cnt_w": cnt(E, v, True),
        "pair_prev": sum(1 for e in E if e[1] == u and e[2] == v),
        "pair_reverse": sum(1 for e in E if e[1] == v and e[2] == u),
        "u_src_in_sum": log(sum(tot(E, x, False) for x in cps(u, False) if x != u)),
        "v_dst_out_cnt": sum(cnt(E, x, True) for x in cps(v, True) if x != v),
        "sg_intermediaries": len((cps(u, True) & cps(v, False)) - {u, v}),
        "cycle_len": cyc,
    }
    return [vals[f] for f in FEATURES]


def test_feature_names_unique_and_grouped():
    assert len(FEATURES) == len(set(FEATURES)) == sum(len(g) for g in GROUPS.values())


@pytest.mark.parametrize("seed", [0, 1])
def test_engine_matches_brute_force(seed):
    ts, src, dst, amt = _stream(seed=seed)
    got = replay(ts, src, dst, amt, WINDOW)
    ref = np.array([_reference(ts, src, dst, amt, i) for i in range(len(ts))], dtype=np.float32)
    for j, name in enumerate(FEATURES):
        assert np.allclose(got[:, j], ref[:, j], rtol=1e-4, atol=1e-3, equal_nan=True), name
    # the stream must actually exercise eviction, cycles and scatter-gather
    assert ts[-1] - ts[0] > 2 * WINDOW
    assert (got[:, FEATURES.index("cycle_len")] > 2).any()
    assert (got[:, FEATURES.index("sg_intermediaries")] > 0).any()


def test_replay_equals_event_by_event_processing():
    ts, src, dst, amt = _stream(n=300, seed=3)
    batch = replay(ts, src, dst, amt, WINDOW)
    state = GraphState(WINDOW)
    online = np.array(
        [
            process(state, int(t), int(u), int(v), float(a))
            for t, u, v, a in zip(ts, src, dst, amt, strict=True)
        ],
        dtype=np.float32,
    )
    assert np.array_equal(batch, online, equal_nan=True)


def test_no_lookahead():
    ts, src, dst, amt = _stream(n=400, seed=4)
    base = replay(ts, src, dst, amt, WINDOW)
    k = 250
    rng = np.random.default_rng(9)
    src2, dst2, amt2 = src.copy(), dst.copy(), amt.copy()
    src2[k:] = rng.integers(0, 30, size=len(ts) - k)
    dst2[k:] = rng.integers(0, 30, size=len(ts) - k)
    amt2[k:] = amt2[k:] * 10
    perturbed = replay(ts, src2, dst2, amt2, WINDOW)
    assert np.array_equal(base[:k], perturbed[:k], equal_nan=True)
    assert not np.array_equal(base[k + 1 :], perturbed[k + 1 :], equal_nan=True)


def test_memory_is_bounded_by_window():
    ts, src, dst, amt = _stream(n=5000, n_acc=500, max_gap=600, seed=5)
    state = GraphState(WINDOW)
    peak = 0
    for t, u, v, a in zip(ts.tolist(), src.tolist(), dst.tolist(), amt.tolist(), strict=True):
        process(state, t, u, v, a)
        peak = max(peak, state.n_edges())
    in_window = int((ts >= ts[-1] - WINDOW).sum())
    assert state.n_edges() == in_window
    max_in_any_window = max(int(((ts >= t - WINDOW) & (ts <= t)).sum()) for t in ts)
    assert peak <= max_in_any_window
    live = set(src[ts >= ts[-1] - WINDOW]) | set(dst[ts >= ts[-1] - WINDOW])
    assert set(state.out_cp) | set(state.in_cp) <= live
    assert set(state.last_out) == set(state.full.out_cnt)


def test_out_of_order_rejected():
    state = GraphState(WINDOW)
    process(state, 100, 1, 2, 5.0)
    with pytest.raises(ValueError):
        process(state, 50, 1, 2, 5.0)
