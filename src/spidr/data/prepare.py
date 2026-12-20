"""Turn raw datasets into (X, y, split) matrices for a named feature set. Cached on disk."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import polars as pl

from spidr.data.elliptic import load_elliptic
from spidr.data.ibm_aml import (
    add_usd_amounts,
    attach_attempts,
    estimate_usd_rates,
    load_transactions,
    parse_patterns,
)
from spidr.data.splits import Split, chronological_split, elliptic_split
from spidr.features.tabular import ibm_tabular_features


@dataclass
class Prepared:
    X: np.ndarray
    y: np.ndarray
    split: Split
    feature_names: list[str]
    meta: dict[str, np.ndarray] = field(default_factory=dict)  # time_step, amount_usd, ...


def prepare_elliptic(root: str | Path, features: str) -> Prepared:
    """Feature sets: local, local_no_ts, all, all_no_ts. Only labeled nodes are returned."""
    d = load_elliptic(root)
    lab = d.labeled
    local_names = ["time_step"] + [f"local_{i}" for i in range(d.x_local.shape[1] - 1)]
    agg_names = [f"agg_{i}" for i in range(d.x_agg.shape[1])]
    base = features.removesuffix("_no_ts")
    if base == "local":
        X, names = d.x_local, local_names
    elif base == "all":
        X, names = d.x_all, local_names + agg_names
    else:
        raise ValueError(f"unknown elliptic feature set {features!r}")
    if features.endswith("_no_ts"):
        X, names = X[:, 1:], names[1:]
    ts = d.time_step[lab]
    return Prepared(X[lab], d.y[lab], elliptic_split(ts), names, {"time_step": ts})


def load_ibm_frame(root: str | Path, variant: str, cache_dir: str | Path = "data/features"
                   ) -> pl.DataFrame:
    """Transfers with USD amounts (rates fit on the train period), attempts and split label."""
    cache = Path(cache_dir) / f"ibm_{variant}_base.parquet"
    if cache.exists():
        return pl.read_parquet(cache)
    root = Path(root)
    df = load_transactions(root, variant)
    patterns = root / f"{variant}_Patterns.txt"
    if patterns.exists():
        df = attach_attempts(df, parse_patterns(patterns))
    sp = chronological_split(df["timestamp"].to_numpy())
    df = df.with_columns(split=pl.Series(np.select([sp.train, sp.val], ["train", "val"], "test")))
    rates = estimate_usd_rates(df.filter(pl.col("split") == "train"))
    missing = (set(df["payment_currency"]) | set(df["receiving_currency"])) - rates.keys()
    if missing:  # fall back to the full-period estimate only for currencies unseen in train
        rates |= {c: r for c, r in estimate_usd_rates(df).items() if c in missing}
    df = add_usd_amounts(df, rates)
    cache.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(cache)
    return df


def prepare_ibm(root: str | Path, variant: str, features: str) -> Prepared:
    """Feature sets: tabular (graph feature sets are added by feature 03)."""
    df = load_ibm_frame(root, variant)
    if features != "tabular":
        raise ValueError(f"unknown ibm feature set {features!r}")
    currencies = sorted(set(df["payment_currency"]) | set(df["receiving_currency"]))
    feats = ibm_tabular_features(df, currencies)
    s = df["split"].to_numpy()
    meta = {"amount_usd": df["amount_paid_usd"].to_numpy(),
            "timestamp": df["timestamp"].to_numpy()}
    if "attempt_id" in df.columns:
        meta["attempt_id"] = df["attempt_id"].fill_null(-1).to_numpy()
    return Prepared(feats.to_numpy().astype(np.float32), df["is_laundering"].to_numpy(),
                    Split(s == "train", s == "val", s == "test"), feats.columns, meta)


def prepare(dataset: str, features: str, data_root: str | Path, variant: str = "HI-Small"
            ) -> Prepared:
    if dataset == "elliptic":
        return prepare_elliptic(data_root, features)
    if dataset == "ibm_aml":
        return prepare_ibm(data_root, variant, features)
    raise ValueError(f"unknown dataset {dataset!r}")
