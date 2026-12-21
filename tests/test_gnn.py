import numpy as np
import pytest

torch = pytest.importorskip("torch")

from spidr.data.prepare import Prepared  # noqa: E402
from spidr.data.splits import Split  # noqa: E402
from spidr.models.gnn_static import DEVICE, EllipticGNN, IBMEdgeGNN  # noqa: E402


def _edge_stream(n=3000, n_acc=200, seed=0):
    rng = np.random.default_rng(seed)
    ts = np.sort(rng.integers(0, 6 * 86400, size=n)).astype(np.int64)
    src = rng.integers(0, n_acc, size=n)
    dst = rng.integers(0, n_acc, size=n)
    y = (rng.random(n) < 0.05).astype(int)
    X = rng.normal(size=(n, 6)).astype(np.float32)
    X[:, 0] += 2 * y
    third = n // 3
    split = Split(
        np.arange(n) < third * 2 - 300,
        (np.arange(n) >= third * 2 - 300) & (np.arange(n) < third * 2 + 300),
        np.arange(n) >= third * 2 + 300,
    )
    meta = {"ts": ts, "src": src, "dst": dst}
    return Prepared(X, y, split, [f"f{i}" for i in range(6)], meta)


def test_recent_incident_matches_brute_force():
    from spidr.models.gnn_static import recent_incident

    rng = np.random.default_rng(0)
    src = torch.as_tensor(rng.integers(0, 30, 400), device=DEVICE)
    dst = torch.as_tensor(rng.integers(0, 30, 400), device=DEVICE)
    nodes = torch.as_tensor([1, 5, 7, 22], device=DEVICE)
    k = 6
    eid, other = recent_incident(src, dst, nodes, k)
    got = sorted(zip(eid.tolist(), other.tolist(), strict=True))
    want = []
    for x in nodes.tolist():
        inc = [
            (i, int(dst[i]) if int(src[i]) == x else int(src[i]))
            for i in range(400)
            if int(src[i]) == x or int(dst[i]) == x
        ]
        # an edge between two listed nodes (or a self-loop) appears once per side
        pairs = [(i, int(dst[i])) for i in range(400) if int(src[i]) == x]
        pairs += [(i, int(src[i])) for i in range(400) if int(dst[i]) == x]
        want += sorted(pairs, reverse=True)[:k]
        assert inc  # every chosen node has edges in this stream
    assert got == sorted(want)


def test_sampling_with_large_caps_equals_full_window():
    from spidr.models.gnn_static import EdgeGNN

    data = _edge_stream()
    m = IBMEdgeGNN(seed=0, window_h=24, chunk_min=60, k1=10_000, k2=10_000)
    m._setup(data)
    m.model = EdgeGNN(data.X.shape[1], 16, 2).to(DEVICE).eval()
    checked = 0
    for t, lo, hi, tgt in m._chunk_batches(data.split.test):
        tg = torch.as_tensor(tgt, device=DEVICE)
        deg_in = torch.bincount(m.dst[lo:hi], minlength=m.n_nodes)
        deg_out = torch.bincount(m.src[lo:hi], minlength=m.n_nodes)
        node_x = torch.log1p(torch.stack([deg_in, deg_out], -1).float())

        def states(ix, t=t, node_x=node_x):
            age = ((t - m.ts_t[ix]) / m.window).unsqueeze(-1)
            e = torch.cat([m.attr[ix], age], -1)
            return m.model.node_states(node_x, m.src[ix], m.dst[ix], e)

        with torch.no_grad():
            hs = states(m._sample(lo, hi, tg))
            hf = states(torch.arange(lo, hi, device=DEVICE))
        ends = torch.unique(torch.cat([m.src[tg], m.dst[tg]]))
        assert torch.allclose(hs[ends], hf[ends], atol=1e-5)
        checked += 1
        if checked == 5:
            break
    assert checked == 5


def test_edge_gnn_is_causal_and_learns():
    data = _edge_stream()
    m = IBMEdgeGNN(seed=0, hidden=16, window_h=24, chunk_min=60, max_epochs=3, patience=3)
    m.fit_graph(data)
    s = m.predict_graph(data)
    assert np.isfinite(s).all() and s[data.split.test].std() > 0

    # perturb everything after a cut inside the test period: earlier scores must not move
    cut_ts = np.quantile(data.meta["ts"][data.split.test], 0.5)
    later = data.meta["ts"] >= cut_ts - (cut_ts % m.chunk)  # whole chunks from the cut on
    meta2 = dict(data.meta)
    rng = np.random.default_rng(1)
    meta2["src"] = np.where(later, rng.integers(0, 200, len(later)), data.meta["src"])
    meta2["dst"] = np.where(later, rng.integers(0, 200, len(later)), data.meta["dst"])
    X2 = data.X.copy()
    X2[later] += 5
    data2 = Prepared(X2, data.y, data.split, data.feature_names, meta2)
    m._setup(data2)
    s2 = m._score(data.split.test)
    early = data.split.test & ~later
    assert early.any()
    # standardisation is fit on train rows only, so earlier inputs are byte-identical
    assert np.allclose(s[early], s2[early], atol=1e-6)


def test_elliptic_gnn_runs():
    rng = np.random.default_rng(0)
    n = 600
    steps = np.repeat(np.arange(1, 50), n // 49 + 1)[:n]
    y_all = rng.choice([1, 0, -1], size=n, p=[0.15, 0.45, 0.4])
    X = rng.normal(size=(n, 8)).astype(np.float32)
    X[:, 0] += 2 * (y_all == 1)
    ei = np.vstack([np.arange(n - 1), np.arange(1, n)])
    lab = y_all >= 0
    ts = steps[lab]
    split = Split(ts < 30, (ts >= 30) & (ts < 35), ts >= 35)
    meta = {
        "X_nodes": X,
        "edge_index": ei,
        "node_rows": np.nonzero(lab)[0],
        "node_split": np.select([steps < 30, steps < 35], [0, 1], 2),
        "time_step": ts,
    }
    data = Prepared(X[lab], y_all[lab], split, [], meta)
    for kind in ("sage", "gat"):
        m = EllipticGNN(kind=kind, max_epochs=40, patience=40).fit_graph(data)
        s = m.predict_graph(data)
        assert s.shape == (lab.sum(),) and np.isfinite(s).all()
        assert m.embeddings(data).shape[0] == lab.sum()


def test_edge_gnn_predicts_the_stream_it_is_given():
    data = _edge_stream()
    other = _edge_stream(n_acc=350, seed=3)
    m = IBMEdgeGNN(seed=0, hidden=16, window_h=24, chunk_min=60, max_epochs=1, patience=1)
    m.fit_graph(data)
    mu = m.scaler[0].copy()
    s_own, s_other = m.predict_graph(data), m.predict_graph(other)
    assert np.array_equal(m.scaler[0], mu)  # frozen at fit time
    assert not np.allclose(s_own[data.split.test], s_other[other.split.test])
    np.testing.assert_allclose(m.predict_graph(data), s_own, atol=1e-6)
