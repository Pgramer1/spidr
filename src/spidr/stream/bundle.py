"""The served model: an R1 XGBoost booster plus everything the online scorer needs.

    uv run python -m spidr.stream.bundle experiments/configs/serve_r1.yaml

Trains on the training split only (early stopping and alert thresholds on validation,
as everywhere else), then writes ``<out>/model.ubj`` and ``<out>/bundle.json``. Bundles
live under ``data/`` and are never committed.
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import polars as pl
import xgboost as xgb
import yaml

from spidr.data.prepare import (
    feature_frame,
    ibm_currencies,
    load_graph_features,
    load_ibm_frame,
    parse_feature_spec,
)
from spidr.eval.metrics import pr_auc, threshold_at_fpr
from spidr.models.baselines import XGB
from spidr.monitoring.drift import fit_histogram

ALERT_FPRS = {"1%": 0.01, "0.1%": 0.001}


@dataclass
class Bundle:
    booster: xgb.Booster
    features: str  # feature spec, e.g. "tabular+graph"
    feature_names: list[str]
    currencies: list[str]  # one-hot layout
    usd_rates: dict[str, float]  # units per USD, fit on train
    window_h: int
    thresholds: dict[str, float]  # validation thresholds per nominal FPR
    meta: dict = field(default_factory=dict)

    def save(self, out: str | Path) -> None:
        out = Path(out)
        out.mkdir(parents=True, exist_ok=True)
        self.booster.save_model(out / "model.ubj")
        self.save_metadata(out)

    def save_metadata(self, out: str | Path) -> None:
        info = {k: v for k, v in self.__dict__.items() if k != "booster"}
        path = Path(out) / "bundle.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(info, indent=1), encoding="utf-8")
        tmp.replace(path)

    @classmethod
    def load(cls, path: str | Path, device: str = "cpu") -> Bundle:
        path = Path(path)
        booster = xgb.Booster()
        booster.load_model(path / "model.ubj")
        booster.set_param({"device": device, "nthread": 1})  # single rows: one thread is fastest
        return cls(
            booster=booster, **json.loads((path / "bundle.json").read_text(encoding="utf-8"))
        )


def usd_rates_of(df: pl.DataFrame) -> dict[str, float]:
    """The rates ``load_ibm_frame`` used (fit on train), read back from its USD columns."""
    r = (
        df.filter(pl.col("amount_paid_usd") > 0)
        .group_by("payment_currency")
        .agg((pl.col("amount_paid") / pl.col("amount_paid_usd")).median().alias("rate"))
    )
    return dict(zip(r["payment_currency"].to_list(), r["rate"].to_list(), strict=True))


def build(cfg: dict) -> Bundle:
    df = load_ibm_frame(cfg["data_root"], cfg["variant"])
    parts, window_h, _ = parse_feature_spec(cfg["features"])
    graph = load_graph_features(df, cfg["variant"], window_h) if "graph" in parts else None
    return build_from_frame(df, graph, cfg)


def drift_reference(booster, features: list[str], X_val: np.ndarray, scores: np.ndarray) -> dict:
    gain = booster.get_score(importance_type="gain")
    top = sorted(
        (i for i, name in enumerate(features) if gain.get(name, gain.get(f"f{i}", 0)) > 0),
        key=lambda i: gain.get(features[i], gain.get(f"f{i}", 0)),
        reverse=True,
    )[:10]
    return {"score": asdict(fit_histogram(scores))} | {
        features[i]: asdict(fit_histogram(X_val[:, i])) for i in top
    }


def refresh_drift_reference(cfg: dict) -> Bundle:
    """Add validation references to a served bundle without replacing its model."""
    bundle = Bundle.load(cfg["out"])
    df = load_ibm_frame(cfg["data_root"], cfg["variant"])
    parts, window_h, _ = parse_feature_spec(bundle.features)
    val = df["split"] == "val"
    graph = (
        load_graph_features(df, cfg["variant"], window_h).filter(val) if "graph" in parts else None
    )
    feats = feature_frame(df.filter(val), bundle.features, bundle.currencies, graph)
    if feats.columns != bundle.feature_names:
        raise ValueError("validation feature layout differs from the served bundle")
    X = feats.to_numpy().astype(np.float32)
    bundle.meta["drift_reference"] = drift_reference(
        bundle.booster, bundle.feature_names, X, bundle.booster.inplace_predict(X)
    )
    bundle.save_metadata(cfg["out"])
    return bundle


def build_from_frame(df: pl.DataFrame, graph: pl.DataFrame | None, cfg: dict) -> Bundle:
    """Fit on ``df``'s train split; ``graph`` = its online graph features (or None)."""
    _, window_h, _ = parse_feature_spec(cfg["features"])
    currencies = ibm_currencies(df)
    feats = feature_frame(df, cfg["features"], currencies, graph)
    X, y, split = feats.to_numpy().astype(np.float32), df["is_laundering"].to_numpy(), df["split"]
    tr, va = (split == "train").to_numpy(), (split == "val").to_numpy()
    t0 = time.perf_counter()
    model = XGB(seed=cfg.get("seed", 0), **cfg.get("params", {}))
    model.fit(X[tr], y[tr], X[va], y[va])
    booster = model.booster[: model.best_iteration + 1]  # predict() needs no iteration_range
    booster.set_param({"device": "cpu", "nthread": 1})  # serving: a few rows at a time
    X_val = X[va]
    s_val = booster.inplace_predict(X_val)
    return Bundle(
        booster=booster,
        features=cfg["features"],
        feature_names=feats.columns,
        currencies=currencies,
        usd_rates=usd_rates_of(df),
        window_h=window_h,
        thresholds={k: threshold_at_fpr(y[va], s_val, f) for k, f in ALERT_FPRS.items()},
        meta={
            "variant": cfg.get("variant"),
            "seed": cfg.get("seed", 0),
            "best_iteration": model.best_iteration,
            "val_pr_auc": pr_auc(y[va], s_val),
            "fit_seconds": round(time.perf_counter() - t0, 1),
            "drift_reference": drift_reference(booster, feats.columns, X_val, s_val),
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("configs", nargs="+", type=Path)
    parser.add_argument("--refresh-drift-reference", action="store_true")
    args = parser.parse_args()
    for path in args.configs:
        cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
        if args.refresh_drift_reference:
            bundle = refresh_drift_reference(cfg)
        else:
            bundle = build(cfg)
            bundle.save(cfg["out"])
        print(f"saved {cfg['out']}: {len(bundle.feature_names)} features", flush=True)
