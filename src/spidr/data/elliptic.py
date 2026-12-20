"""Elliptic Bitcoin dataset loader (Kaggle: ellipticco/elliptic-data-set).

Expected files in ``root`` (as shipped by Kaggle):
  elliptic_txs_features.csv   no header: txId, time_step, 93 local, 72 aggregated
  elliptic_txs_classes.csv    txId,class  with class in {"1" illicit, "2" licit, "unknown"}
  elliptic_txs_edgelist.csv   txId1,txId2

Nodes are transactions; edges are BTC flows. Edges never cross time steps.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import polars as pl

N_LOCAL = 93  # local features excluding time_step
N_AGG = 72


@dataclass
class EllipticData:
    tx_id: np.ndarray  # (N,) original transaction ids
    time_step: np.ndarray  # (N,) 1..49
    x_local: np.ndarray  # (N, 94) time_step + 93 local features
    x_agg: np.ndarray  # (N, 72) pre-aggregated 1-hop neighbour features
    y: np.ndarray  # (N,) 1 illicit, 0 licit, -1 unknown
    edge_index: np.ndarray  # (2, E) int64, indices into the node arrays

    @property
    def labeled(self) -> np.ndarray:
        return self.y >= 0

    @property
    def x_all(self) -> np.ndarray:
        return np.hstack([self.x_local, self.x_agg])

    def __repr__(self) -> str:
        n_ill = int((self.y == 1).sum())
        n_lic = int((self.y == 0).sum())
        return (
            f"EllipticData(nodes={len(self.tx_id)}, edges={self.edge_index.shape[1]}, "
            f"illicit={n_ill}, licit={n_lic}, unknown={len(self.y) - n_ill - n_lic})"
        )


def load_elliptic(root: str | Path) -> EllipticData:
    root = Path(root)
    feats = pl.read_csv(root / "elliptic_txs_features.csv", has_header=False)
    expected = 2 + N_LOCAL + N_AGG
    if feats.width != expected:
        raise ValueError(f"expected {expected} feature columns, got {feats.width}")
    arr = feats.to_numpy()
    tx_id = arr[:, 0].astype(np.int64)
    time_step = arr[:, 1].astype(np.int64)
    x_local = arr[:, 1 : 2 + N_LOCAL].astype(np.float32)
    x_agg = arr[:, 2 + N_LOCAL :].astype(np.float32)

    classes = pl.read_csv(root / "elliptic_txs_classes.csv", schema_overrides={"class": pl.Utf8})
    label_map = {"1": 1, "2": 0, "unknown": -1}
    cls = dict(
        zip(
            classes["txId"].to_list(),
            (label_map[c] for c in classes["class"].to_list()),
            strict=True,
        )
    )
    y = np.array([cls.get(t, -1) for t in tx_id], dtype=np.int64)

    edges = pl.read_csv(root / "elliptic_txs_edgelist.csv").to_numpy().astype(np.int64)
    index_of = {t: i for i, t in enumerate(tx_id)}
    src = np.array([index_of[a] for a in edges[:, 0]], dtype=np.int64)
    dst = np.array([index_of[b] for b in edges[:, 1]], dtype=np.int64)
    return EllipticData(tx_id, time_step, x_local, x_agg, y, np.vstack([src, dst]))
