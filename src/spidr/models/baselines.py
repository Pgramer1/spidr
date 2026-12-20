"""Tabular models: logistic regression floor and XGBoost."""

from __future__ import annotations

from functools import cache
from typing import Protocol

import numpy as np
import xgboost as xgb
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


class Model(Protocol):
    def fit(self, X, y, X_val, y_val) -> Model: ...
    def predict(self, X) -> np.ndarray: ...


@cache
def xgb_device() -> str:
    """'cuda' if this XGBoost build can train on a GPU here, else 'cpu'."""
    try:
        X = np.random.default_rng(0).random((64, 3))
        xgb.train(
            {"device": "cuda", "tree_method": "hist", "verbosity": 0},
            xgb.DMatrix(X, label=(X[:, 0] > 0.5)),
            num_boost_round=1,
        )
        return "cuda"
    except xgb.core.XGBoostError:
        return "cpu"


class LogReg:
    def __init__(self, seed: int = 0):
        self.pipe = make_pipeline(
            StandardScaler(),
            LogisticRegression(class_weight="balanced", max_iter=3000, random_state=seed),
        )

    def fit(self, X, y, X_val=None, y_val=None) -> LogReg:
        self.pipe.fit(np.nan_to_num(X), y)
        return self

    def predict(self, X) -> np.ndarray:
        return self.pipe.predict_proba(np.nan_to_num(X))[:, 1]


class XGB:
    """XGBoost with early stopping on validation PR-AUC and prevalence-based class weighting."""

    DEFAULTS = {
        "objective": "binary:logistic",
        "eval_metric": "aucpr",
        "tree_method": "hist",
        "learning_rate": 0.05,
        "max_depth": 6,
        "min_child_weight": 1,
        "subsample": 0.8,
        "colsample_bytree": 0.8,
        "reg_lambda": 1.0,
    }

    def __init__(
        self, seed: int = 0, num_boost_round: int = 3000, early_stopping_rounds: int = 100, **params
    ):
        self.params = {**self.DEFAULTS, **params, "seed": seed}
        self.params.setdefault("device", xgb_device())
        self.num_boost_round = num_boost_round
        self.early_stopping_rounds = early_stopping_rounds
        self.booster: xgb.Booster | None = None

    def fit(self, X, y, X_val, y_val) -> XGB:
        y = np.asarray(y)
        params = dict(self.params)
        params.setdefault("scale_pos_weight", float((y == 0).sum() / max((y == 1).sum(), 1)))
        dtrain, dval = xgb.DMatrix(X, label=y), xgb.DMatrix(X_val, label=y_val)
        self.booster = xgb.train(
            params,
            dtrain,
            num_boost_round=self.num_boost_round,
            evals=[(dval, "val")],
            verbose_eval=False,
            early_stopping_rounds=self.early_stopping_rounds,
        )
        return self

    def predict(self, X) -> np.ndarray:
        assert self.booster is not None, "fit first"
        return self.booster.inplace_predict(X, iteration_range=(0, self.booster.best_iteration + 1))

    @property
    def best_iteration(self) -> int:
        return int(self.booster.best_iteration) if self.booster else -1


def make_model(name: str, seed: int, params: dict | None = None) -> Model:
    params = params or {}
    if name == "lr":
        return LogReg(seed=seed, **params)
    if name == "xgb":
        return XGB(seed=seed, **params)
    if name in ("sage", "gat", "mlp"):
        from spidr.models.gnn_static import EllipticGNN

        return EllipticGNN(kind=name, seed=seed, **params)
    if name == "sage_xgb":
        from spidr.models.gnn_static import GNNEmbeddingXGB

        return GNNEmbeddingXGB(seed=seed, **params)
    if name == "tgn":
        from spidr.models.tgn import TGN

        return TGN(seed=seed, **params)
    if name == "edge_gnn":
        from spidr.models.gnn_static import IBMEdgeGNN

        return IBMEdgeGNN(seed=seed, **params)
    raise ValueError(f"unknown model {name!r}")
