"""Our own graph features for Elliptic (on top of its 72 pre-aggregated ones).

- Structural: in/out degree and PageRank (scaled by node count so 1.0 is average).
- Neighbour risk (stacking): a first-stage XGBoost on local features scores every node,
  then each node gets the max / mean score of its in- and out-neighbours. Labeled train
  nodes are scored out-of-fold (folds grouped by time step), so no node ever sees a
  score produced by a model trained on its own label. Val / test / unlabeled nodes are
  scored by a model trained on all labeled train nodes.
"""

from __future__ import annotations

import numpy as np
import scipy.sparse as sp

from spidr.models.baselines import XGB

STRUCT_NAMES = ["in_deg", "out_deg", "pagerank"]
RISK_NAMES = ["in_nbr_score_max", "in_nbr_score_mean", "out_nbr_score_max", "out_nbr_score_mean"]


def _adjacency(edge_index: np.ndarray, n: int) -> sp.csr_matrix:
    src, dst = edge_index
    return sp.csr_matrix((np.ones(len(src)), (src, dst)), shape=(n, n))


def pagerank(A: sp.csr_matrix, damping: float = 0.85, tol: float = 1e-10,
             max_iter: int = 200) -> np.ndarray:
    n = A.shape[0]
    out_deg = np.asarray(A.sum(axis=1)).ravel()
    inv = np.divide(1.0, out_deg, out=np.zeros(n), where=out_deg > 0)
    P = sp.diags(inv) @ A  # row-stochastic for non-dangling rows
    r = np.full(n, 1.0 / n)
    for _ in range(max_iter):
        dangling = r[out_deg == 0].sum()
        r_new = damping * (P.T @ r + dangling / n) + (1 - damping) / n
        if np.abs(r_new - r).sum() < tol:
            return r_new
        r = r_new
    return r


def structural_features(edge_index: np.ndarray, n: int) -> np.ndarray:
    A = _adjacency(edge_index, n)
    in_deg = np.asarray(A.sum(axis=0)).ravel()
    out_deg = np.asarray(A.sum(axis=1)).ravel()
    return np.column_stack([in_deg, out_deg, pagerank(A) * n]).astype(np.float32)


def first_stage_scores(X: np.ndarray, y: np.ndarray, time_step: np.ndarray,
                       train: np.ndarray, val: np.ndarray, n_folds: int = 5,
                       seed: int = 0) -> np.ndarray:
    """Leak-free first-stage scores for every node (see module docstring)."""
    lab_train = train & (y >= 0)
    params = {"num_boost_round": 400, "early_stopping_rounds": 50}
    full = XGB(seed=seed, **params).fit(X[lab_train], y[lab_train], X[val & (y >= 0)],
                                        y[val & (y >= 0)])
    scores = full.predict(X)
    steps = np.unique(time_step[train])
    for k, fold_steps in enumerate(np.array_split(steps, n_folds)):
        hold = lab_train & np.isin(time_step, fold_steps)
        fit = lab_train & ~hold
        m = XGB(seed=seed + k + 1, **params).fit(X[fit], y[fit], X[hold], y[hold])
        scores[hold] = m.predict(X[hold])
    return scores


def neighbour_risk(edge_index: np.ndarray, scores: np.ndarray) -> np.ndarray:
    n = len(scores)
    A = _adjacency(edge_index, n)

    def agg(M: sp.csr_matrix) -> tuple[np.ndarray, np.ndarray]:
        M = M.tocsr()
        deg = np.diff(M.indptr)
        vals = scores[M.indices]
        mx = np.zeros(n)
        nonempty = deg > 0
        mx[nonempty] = np.maximum.reduceat(vals, M.indptr[:-1][nonempty]) if vals.size else 0
        mean = np.divide(np.asarray(M @ scores).ravel(), deg, out=np.zeros(n), where=nonempty)
        return mx, mean

    in_max, in_mean = agg(A.T)  # row i lists sources of edges into i
    out_max, out_mean = agg(A)
    return np.column_stack([in_max, in_mean, out_max, out_mean]).astype(np.float32)
