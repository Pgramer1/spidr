"""Online graph features for a transfer u -> v, computed from strictly earlier transfers.

The same ``process`` call is used to build training data (``replay``) and inside the
stream processor, so offline and online features are identical by construction.

Rule: advance the clock, featurize against the current state, then insert.
"""

from __future__ import annotations

import math
import time

import numpy as np

from spidr.features.graph_state import GraphState

FANOUT_CAP = 50  # neighbours expanded per node in 2-hop / cycle search
SG_SCAN_CAP = 200  # max counterparties scanned for scatter-gather intermediaries
CYCLE_MAX_HOPS = 3  # path v -> ... -> u of <= 3 hops, i.e. cycles of length <= 4
CYCLE_NODE_BUDGET = 500

GROUPS: dict[str, list[str]] = {
    "velocity": [
        "u_out_cnt_1h",
        "u_out_cnt_24h",
        "u_out_cnt_w",
        "v_in_cnt_1h",
        "v_in_cnt_24h",
        "v_in_cnt_w",
        "u_secs_since_out",
        "u_secs_since_in",
        "v_secs_since_in",
    ],
    "flow": [
        "u_out_sum_w",
        "u_in_sum_w",
        "v_in_sum_w",
        "v_out_sum_w",
        "u_out_sum_24h",
        "v_in_sum_24h",
        "u_amt_rel",
        "u_passthrough",
        "v_passthrough",
    ],
    "counterparty": [
        "u_out_uniq",
        "u_in_uniq",
        "v_in_uniq",
        "v_out_uniq",
        "u_in_cnt_w",
        "v_out_cnt_w",
    ],
    "pair": ["pair_prev", "pair_reverse"],
    "twohop": ["u_src_in_sum", "v_dst_out_cnt"],
    "scatter_gather": ["sg_intermediaries"],
    "cycle": ["cycle_len"],
}
FEATURES: list[str] = [f for fs in GROUPS.values() for f in fs]
_log = math.log1p
_nan = float("nan")


def _cycle_len(state: GraphState, u: int, v: int) -> int:
    """Length of the shortest cycle the new edge u->v would close (0 = none within limits)."""
    if u == v:
        return 0
    out_cp = state.out_cp
    frontier = [v]
    seen = {v}
    budget = CYCLE_NODE_BUDGET
    for hops in range(1, CYCLE_MAX_HOPS + 1):
        nxt = []
        for x in frontier:
            d = out_cp.get(x)
            if not d:
                continue
            for i, y in enumerate(d):
                if i >= FANOUT_CAP:
                    break
                if y == u:
                    return hops + 1
                if y not in seen:
                    seen.add(y)
                    nxt.append(y)
                    budget -= 1
                    if budget <= 0:
                        return 0
        frontier = nxt
        if not frontier:
            break
    return 0


def featurize(state: GraphState, ts: int, u: int, v: int, a: float) -> tuple:
    """Feature tuple in ``FEATURES`` order. ``state`` must already be advanced to ``ts``."""
    full = state.full
    s1h, s24h = state.subs
    w = state.window
    out_cp, in_cp = state.out_cp, state.in_cp

    u_out_cnt = full.out_cnt.get(u, 0)
    u_out_sum = full.out_sum.get(u, 0.0)
    u_in_cnt = full.in_cnt.get(u, 0)
    u_in_sum = full.in_sum.get(u, 0.0)
    v_in_cnt = full.in_cnt.get(v, 0)
    v_in_sum = full.in_sum.get(v, 0.0)
    v_out_cnt = full.out_cnt.get(v, 0)
    v_out_sum = full.out_sum.get(v, 0.0)

    u_out = out_cp.get(u) or {}
    u_in = in_cp.get(u) or {}
    v_in = in_cp.get(v) or {}
    v_out = out_cp.get(v) or {}

    lo, li = state.last_out, state.last_in
    u_since_out = ts - lo[u] if u in lo else w
    u_since_in = ts - li[u] if u in li else w
    v_since_in = ts - li[v] if v in li else w

    # 2-hop: money that reached u's sources; activity of v's destinations.
    u_src_in = 0.0
    for i, x in enumerate(u_in):
        if i >= FANOUT_CAP:
            break
        if x != u:
            u_src_in += full.in_sum.get(x, 0.0)
    v_dst_out = 0
    for i, x in enumerate(v_out):
        if i >= FANOUT_CAP:
            break
        if x != v:
            v_dst_out += full.out_cnt.get(x, 0)

    # Scatter-gather: intermediaries w with u -> w and w -> v.
    small, big = (u_out, v_in) if len(u_out) <= len(v_in) else (v_in, u_out)
    sg = 0
    for i, x in enumerate(small):
        if i >= SG_SCAN_CAP:
            break
        if x != u and x != v and x in big:
            sg += 1

    return (
        # velocity
        s1h.out_cnt.get(u, 0),
        s24h.out_cnt.get(u, 0),
        u_out_cnt,
        s1h.in_cnt.get(v, 0),
        s24h.in_cnt.get(v, 0),
        v_in_cnt,
        u_since_out,
        u_since_in,
        v_since_in,
        # flow
        _log(u_out_sum),
        _log(u_in_sum),
        _log(v_in_sum),
        _log(v_out_sum),
        _log(s24h.out_sum.get(u, 0.0)),
        _log(s24h.in_sum.get(v, 0.0)),
        a / (u_out_sum / u_out_cnt) if u_out_cnt and u_out_sum > 0 else _nan,
        u_in_sum / (u_out_sum + a) if (u_out_sum + a) > 0 else 0.0,
        v_out_sum / (v_in_sum + a) if (v_in_sum + a) > 0 else 0.0,
        # counterparty
        len(u_out),
        len(u_in),
        len(v_in),
        len(v_out),
        u_in_cnt,
        v_out_cnt,
        # pair
        u_out.get(v, 0),
        v_out.get(u, 0),
        # twohop
        _log(u_src_in),
        v_dst_out,
        # scatter_gather
        sg,
        # cycle
        _cycle_len(state, u, v),
    )


def process(state: GraphState, ts: int, u: int, v: int, a: float) -> tuple:
    """Featurize a transfer against the past, then add it to the graph."""
    state.advance(ts)
    f = featurize(state, ts, u, v, a)
    state.insert(ts, u, v, a)
    return f


def replay(
    ts: np.ndarray,
    src: np.ndarray,
    dst: np.ndarray,
    amt: np.ndarray,
    window: int,
    log_every: int = 0,
) -> np.ndarray:
    """Stream every transfer through a fresh ``GraphState``. Inputs must be time-sorted."""
    n = len(ts)
    out = np.empty((n, len(FEATURES)), dtype=np.float32)
    state = GraphState(window)
    ts_l, src_l, dst_l, amt_l = ts.tolist(), src.tolist(), dst.tolist(), amt.tolist()
    t0 = time.perf_counter()
    for i in range(n):
        out[i] = process(state, ts_l[i], src_l[i], dst_l[i], amt_l[i])
        if log_every and (i + 1) % log_every == 0:
            el = time.perf_counter() - t0
            print(
                f"  replay {i + 1:,}/{n:,}  {(i + 1) / el:,.0f} txn/s  "
                f"window edges {state.n_edges():,}",
                flush=True,
            )
    return out
