import numpy as np
import pytest

from spidr.features import elliptic_graph as eg


def test_pagerank_matches_networkx_style_reference():
    # 0->1, 1->2, 2->0, 2->3 ; node 3 dangling
    ei = np.array([[0, 1, 2, 2], [1, 2, 0, 3]])
    A = eg._adjacency(ei, 4)
    r = eg.pagerank(A)
    assert r.sum() == pytest.approx(1.0)
    # brute-force power iteration on the dense Google matrix
    n, d = 4, 0.85
    M = np.zeros((n, n))
    for s, t in ei.T:
        M[t, s] += 1
    for j in range(n):
        col = M[:, j].sum()
        M[:, j] = M[:, j] / col if col else 1.0 / n
    G = d * M + (1 - d) / n
    x = np.full(n, 1 / n)
    for _ in range(500):
        x = G @ x
    assert np.allclose(r, x, atol=1e-8)


def test_structural_features_degrees():
    ei = np.array([[0, 0, 1], [1, 2, 2]])
    f = eg.structural_features(ei, 4)
    assert f[:, 0].tolist() == [0, 1, 2, 0] and f[:, 1].tolist() == [2, 1, 0, 0]


def test_neighbour_risk():
    ei = np.array([[0, 1, 2], [2, 2, 3]])  # 0->2, 1->2, 2->3
    s = np.array([0.1, 0.9, 0.5, 0.2])
    r = eg.neighbour_risk(ei, s)
    in_max, in_mean, out_max, out_mean = r.T
    assert in_max[2] == pytest.approx(0.9) and in_mean[2] == pytest.approx(0.5)
    assert out_max[2] == pytest.approx(0.2) and out_mean[0] == pytest.approx(0.5)
    assert in_max[0] == 0 and out_max[3] == 0


def test_first_stage_is_out_of_fold():
    """On pure noise, in-sample scores would memorise labels (AUC ~1); OOF must stay ~0.5."""
    from sklearn.metrics import roc_auc_score

    rng = np.random.default_rng(0)
    n = 3000
    ts = rng.integers(1, 40, size=n)
    y = (rng.random(n) < 0.3).astype(int)
    X = rng.normal(size=(n, 8))
    train, val = ts < 30, (ts >= 30) & (ts < 35)
    s = eg.first_stage_scores(X, y, ts, train, val, n_folds=3)
    assert np.isfinite(s).all()
    assert roc_auc_score(y[train], s[train]) < 0.6
