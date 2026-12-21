import numpy as np
import pytest

torch = pytest.importorskip("torch")

from test_gnn import _edge_stream  # noqa: E402

from spidr.data.prepare import Prepared  # noqa: E402
from spidr.models.tgn import TGN  # noqa: E402


def _scores(m, data):
    out = np.zeros(len(data.y), dtype=np.float32)
    m._setup(data)
    m._reset()
    m._run_eval(0, len(data.y), out)
    return out


def test_tgn_trains_and_memory_moves():
    data = _edge_stream()
    m = TGN(seed=0, batch_size=200, memory_dim=16, time_dim=8, emb_dim=16, max_epochs=2)
    m.fit_graph(data)
    s = m.predict_graph(data)
    assert np.isfinite(s).all() and s[data.split.test].std() > 0
    assert m.net.memory.abs().sum() > 0  # memory changed during the replay
    assert m.us_per_edge > 0


def test_tgn_batch_k_ignores_later_batches():
    data = _edge_stream()
    m = TGN(seed=0, batch_size=200, memory_dim=16, time_dim=8, emb_dim=16, max_epochs=1)
    m.fit_graph(data)
    s1 = _scores(m, data)

    cut = 2400  # a batch boundary inside test (standardisation is fit on train rows)
    rng = np.random.default_rng(1)
    meta2 = dict(data.meta)
    meta2["src"] = data.meta["src"].copy()
    meta2["dst"] = data.meta["dst"].copy()
    meta2["src"][cut:] = rng.integers(0, 200, len(data.y) - cut)
    meta2["dst"][cut:] = rng.integers(0, 200, len(data.y) - cut)
    X2 = data.X.copy()
    X2[cut:] += 5
    s2 = _scores(m, Prepared(X2, data.y, data.split, data.feature_names, meta2))

    assert np.allclose(s1[:cut], s2[:cut], atol=1e-6)
    assert not np.allclose(s1[cut:], s2[cut:])


def test_tgn_events_within_a_batch_do_not_see_each_other():
    data = _edge_stream()
    m = TGN(seed=0, batch_size=200, memory_dim=16, time_dim=8, emb_dim=16, max_epochs=1)
    m.fit_graph(data)
    s1 = _scores(m, data)
    X2 = data.X.copy()
    X2[1799] += 5  # last row of the batch [1600, 1800)
    s2 = _scores(m, Prepared(X2, data.y, data.split, data.feature_names, data.meta))
    assert np.allclose(s1[1600:1799], s2[1600:1799], atol=1e-6)


def test_tgn_scores_another_stream_with_frozen_scaler():
    """HI -> LI transfer: a new account set resizes memory, standardisation stays the train one."""
    data = _edge_stream()
    other = _edge_stream(n_acc=350, seed=3)
    other.X[:] += 3.0  # a shifted feature distribution must not refit the scaler
    m = TGN(seed=0, batch_size=200, memory_dim=16, time_dim=8, emb_dim=16, max_epochs=1)
    m.fit_graph(data)
    mu, sd = (a.copy() for a in m.scaler)
    s = m.predict_graph(other)
    assert np.isfinite(s).all() and s[other.split.test].std() > 0
    assert m.net.memory.shape[0] == m.n_nodes > 200
    assert np.array_equal(m.scaler[0], mu) and np.array_equal(m.scaler[1], sd)
    m.fit_graph(data)  # refitting refits the scaler on the new training stream
    assert np.allclose(m.scaler[0], mu)
