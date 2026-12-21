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
from spidr.features import elliptic_graph as eg
from spidr.features.online import FEATURES, GROUPS, replay
from spidr.features.tabular import TABULAR_GROUPS, ibm_tabular_features


@dataclass
class Prepared:
    X: np.ndarray
    y: np.ndarray
    split: Split
    feature_names: list[str]
    meta: dict[str, np.ndarray] = field(default_factory=dict)  # time_step, amount_usd, ...


def prepare_elliptic(root: str | Path, features: str) -> Prepared:
    """Feature sets: local, local_no_ts, all, all_no_ts, each optionally with '+graph'
    (our structural + neighbour-risk features). Only labeled nodes are returned."""
    d = load_elliptic(root)
    lab = d.labeled
    features, _, extra = features.partition("+")
    if extra not in ("", "graph"):
        raise ValueError(f"unknown elliptic feature extra {extra!r}")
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
    if extra == "graph":
        full_split = elliptic_split(d.time_step)
        scores = eg.first_stage_scores(
            d.x_local[:, 1:], d.y, d.time_step, full_split.train, full_split.val
        )
        X = np.hstack(
            [
                X,
                eg.structural_features(d.edge_index, len(d.y)),
                eg.neighbour_risk(d.edge_index, scores),
            ]
        )
        names = names + eg.STRUCT_NAMES + eg.RISK_NAMES
    ts = d.time_step[lab]
    node_sp = elliptic_split(d.time_step)
    meta = {
        "time_step": ts,
        "X_nodes": X,
        "edge_index": d.edge_index,
        "node_rows": np.nonzero(lab)[0],
        "node_split": np.select([node_sp.train, node_sp.val], [0, 1], 2),
    }
    return Prepared(X[lab], d.y[lab], elliptic_split(ts), names, meta)


def tail_start(timestamps: pl.Series, min_share_of_median: float = 0.01):
    """First day from which daily volume stays below ``min_share_of_median`` of the median day.

    AMLworld stops simulating normal activity before laundering chains finish, so its
    last days are almost all laundering. Evaluating on them inflates every metric.
    Returns None when there is no such tail.
    """
    days = timestamps.dt.date().value_counts().sort(timestamps.name)
    counts = days["count"].to_numpy()
    low = counts < min_share_of_median * np.median(counts)
    if not low[-1]:
        return None
    i = len(low) - 1
    while i > 0 and low[i - 1]:
        i -= 1
    return days[timestamps.name][i]


def load_ibm_frame(
    root: str | Path, variant: str, cache_dir: str | Path = "data/features"
) -> pl.DataFrame:
    """Transfers with USD amounts (rates fit on train), attempts and a ``split`` label.

    ``split`` is train / val / test (chronological 60/20/20) or ``tail`` for the
    low-volume end of the simulation, which is excluded from evaluation.
    """
    cache = Path(cache_dir) / f"ibm_{variant}_base.parquet"
    if cache.exists():
        return pl.read_parquet(cache)
    root = Path(root)
    df = load_transactions(root, variant)
    patterns = root / f"{variant}_Patterns.txt"
    if patterns.exists():
        df = attach_attempts(df, parse_patterns(patterns))
    cut = tail_start(df["timestamp"])
    in_tail = (df["timestamp"].dt.date() >= cut).to_numpy() if cut else np.zeros(df.height, bool)
    sp = chronological_split(df["timestamp"].to_numpy()[~in_tail])
    labels = np.full(df.height, "tail", dtype=object)
    labels[~in_tail] = np.select([sp.train, sp.val], ["train", "val"], "test")
    df = df.with_columns(split=pl.Series(labels.astype(str)))
    rates = estimate_usd_rates(df.filter(pl.col("split") == "train"))
    missing = (set(df["payment_currency"]) | set(df["receiving_currency"])) - rates.keys()
    if missing:  # fall back to the full-period estimate only for currencies unseen in train
        rates |= {c: r for c, r in estimate_usd_rates(df).items() if c in missing}
    df = add_usd_amounts(df, rates)
    cache.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(cache)
    return df


def account_ids(df: pl.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Dense integer ids for the src / dst account keys."""
    acc = pl.concat([df["src"], df["dst"]]).unique().sort()
    ids = pl.Series(np.arange(acc.len(), dtype=np.int64))
    return (
        df["src"].replace_strict(acc, ids).to_numpy(),
        df["dst"].replace_strict(acc, ids).to_numpy(),
    )


def load_graph_features(
    df: pl.DataFrame, variant: str, window_h: int, cache_dir: str | Path = "data/features"
) -> pl.DataFrame:
    """Online graph features for every transfer (replayed in time order), cached on disk."""
    cache = Path(cache_dir) / f"ibm_{variant}_graph_{window_h}h.parquet"
    if cache.exists():
        return pl.read_parquet(cache)
    out = compute_graph_features(df, window_h)
    cache.parent.mkdir(parents=True, exist_ok=True)
    out.write_parquet(cache)
    return out


def compute_graph_features(df: pl.DataFrame, window_h: int) -> pl.DataFrame:
    """Replay ``df`` (sorted by txn_id) through the online feature engine. Not cached."""
    src, dst = account_ids(df)
    ts = df["timestamp"].dt.epoch("s").to_numpy()
    X = replay(ts, src, dst, df["amount_paid_usd"].to_numpy(), window_h * 3600, log_every=1_000_000)
    return pl.DataFrame(X, schema=FEATURES).with_columns(txn_id=df["txn_id"])


def parse_feature_spec(spec: str) -> tuple[list[str], int, list[str]]:
    """'tabular+graph@24h-cycle' -> (['tabular', 'graph'], 24, ['cycle']).

    Dropped groups are graph groups (``online.GROUPS``) or tabular ones (``TABULAR_GROUPS``).
    """
    base, *drop = spec.split("-")
    window_h = 72
    if "@" in base:
        base, win = base.split("@")
        window_h = int(win.removesuffix("h"))
    parts = base.split("+")
    unknown = (set(parts) - {"tabular", "graph"}) | (
        set(drop) - GROUPS.keys() - TABULAR_GROUPS.keys()
    )
    if unknown:
        raise ValueError(f"unknown feature parts {sorted(unknown)} in {spec!r}")
    return parts, window_h, drop


def ibm_currencies(df: pl.DataFrame) -> list[str]:
    """The currency one-hot layout: every currency in the frame, sorted."""
    return sorted(set(df["payment_currency"]) | set(df["receiving_currency"]))


def feature_frame(
    df: pl.DataFrame, features: str, currencies: list[str], graph: pl.DataFrame | None
) -> pl.DataFrame:
    """Model input columns for an IBM-schema frame (USD amounts added), in a fixed order:
    tabular, then graph, minus dropped groups. Shared by training and the stream scorer,
    so both build exactly the same layout. ``graph`` holds ``online.FEATURES`` per row."""
    parts, _, drop = parse_feature_spec(features)
    frames = []
    if "tabular" in parts:
        tab = ibm_tabular_features(df, currencies)
        frames.append(tab.drop([c for grp in drop for c in TABULAR_GROUPS.get(grp, [])]))
    if "graph" in parts:
        if graph is None:
            raise ValueError(f"{features!r} needs graph features")
        g = graph.drop("txn_id", strict=False)
        frames.append(g.drop([c for grp in drop for c in GROUPS.get(grp, [])]))
    return pl.concat(frames, how="horizontal")


def prepare_ibm(root: str | Path, variant: str, features: str) -> Prepared:
    """Feature specs like 'tabular', 'graph', 'tabular+graph@24h', 'tabular+graph-cycle'."""
    return prepare_ibm_frame(load_ibm_frame(root, variant), features, variant=variant)


def prepare_ibm_frame(
    df: pl.DataFrame,
    features: str,
    variant: str | None = None,
    graph: pl.DataFrame | None = None,
) -> Prepared:
    """Build features for an IBM-schema frame. Graph features come from ``graph`` if given,
    else from the on-disk cache for ``variant``."""
    parts, window_h, _ = parse_feature_spec(features)
    if "graph" in parts and graph is None:
        graph = load_graph_features(df, variant, window_h)
    feats = feature_frame(df, features, ibm_currencies(df), graph)
    s = df["split"].to_numpy()
    src, dst = account_ids(df)
    meta = {
        "amount_usd": df["amount_paid_usd"].to_numpy(),
        "timestamp": df["timestamp"].to_numpy(),
        "ts": df["timestamp"].dt.epoch("s").to_numpy(),
        "src": src,
        "dst": dst,
    }
    if "attempt_id" in df.columns:
        meta["attempt_id"] = df["attempt_id"].fill_null(-1).to_numpy()
        meta["pattern"] = df["pattern"].fill_null("").to_numpy()
    return Prepared(
        feats.to_numpy().astype(np.float32),
        df["is_laundering"].to_numpy(),
        Split(s == "train", s == "val", s == "test"),
        feats.columns,
        meta,
    )


def prepare(
    dataset: str, features: str, data_root: str | Path, variant: str = "HI-Small"
) -> Prepared:
    if dataset == "elliptic":
        return prepare_elliptic(data_root, features)
    if dataset == "ibm_aml":
        return prepare_ibm(data_root, variant, features)
    raise ValueError(f"unknown dataset {dataset!r}")
