"""Online scoring: raw transfer messages -> the training feature layout -> R1 score.

Graph features come from ``features.online.process`` (featurize, then insert) and the
tabular ones from ``feature_frame``, the function that builds the training matrix, so
the online row equals the offline row. The scorer keeps no other state than the
bounded ``GraphState`` and the account-key -> id map (compacted to accounts still in
the window).

Exact parity also needs the same history: dict insertion order inside ``GraphState``
decides which neighbours the capped searches visit, so the state must come from
replaying the stream from its start (``warm``), not from a cold start mid-stream.
"""

from __future__ import annotations

import pickle
from pathlib import Path

import numpy as np
import polars as pl
import xgboost as xgb

from spidr.data.ibm_aml import add_usd_amounts
from spidr.data.prepare import feature_frame, parse_feature_spec
from spidr.features.graph_state import GraphState
from spidr.features.online import FEATURES, process
from spidr.stream.bundle import Bundle

# A transfer on the wire. Labels (is_laundering, attempt_id, pattern) may ride along for
# the demo and evaluation; the scorer never reads them.
FIELDS = (
    "txn_id",
    "ts",  # epoch seconds, minute resolution
    "from_bank",
    "from_account",
    "to_bank",
    "to_account",
    "amount_paid",
    "payment_currency",
    "amount_received",
    "receiving_currency",
    "payment_format",
)


def wire_frame(df: pl.DataFrame) -> pl.DataFrame:
    """Training-schema frame -> one column per wire field (plus labels when present)."""
    labels = [c for c in ("is_laundering", "attempt_id", "pattern") if c in df.columns]
    return df.with_columns(ts=pl.col("timestamp").dt.epoch("s")).select(*FIELDS, *labels)


def to_messages(df: pl.DataFrame) -> list[dict]:
    """Wire messages for a training-schema frame; null labels are left out."""
    return [{k: v for k, v in r.items() if v is not None} for r in wire_frame(df).to_dicts()]


def messages_frame(msgs: list[dict], rates: dict[str, float]) -> pl.DataFrame:
    """Wire messages -> the normalised IBM frame ``feature_frame`` expects."""
    df = pl.DataFrame(
        {k: [m[k] for m in msgs] for k in FIELDS},
        schema_overrides={"ts": pl.Int64, "from_bank": pl.Int64, "to_bank": pl.Int64},
    )
    df = df.with_columns(
        timestamp=pl.from_epoch("ts", time_unit="s").cast(pl.Datetime("us")),
        src=pl.format("{}:{}", "from_bank", "from_account"),
        dst=pl.format("{}:{}", "to_bank", "to_account"),
        amount_paid=pl.col("amount_paid").cast(pl.Float64),
        amount_received=pl.col("amount_received").cast(pl.Float64),
    )
    return add_usd_amounts(df, rates)


class OnlineScorer:
    def __init__(self, bundle: Bundle):
        self.bundle = bundle
        parts, _, _ = parse_feature_spec(bundle.features)
        self.uses_graph = "graph" in parts
        self.state = GraphState(bundle.window_h * 3600)
        self.ids: dict[str, int] = {}
        self.keys: dict[int, str] = {}  # reverse of ids (not snapshotted; rebuilt)
        self.next_id = 0
        self.last_txn_id = -1  # newest transfer folded into the state
        self.offset = -1  # newest stream offset folded into the state (set by the caller)

    # -- graph state ---------------------------------------------------------------
    def _id(self, key: str) -> int:
        i = self.ids.get(key)
        if i is None:
            i = self.ids[key] = self.next_id
            self.keys[i] = key
            self.next_id += 1
        return i

    def _graph(self, ts, src, dst, amt) -> np.ndarray:
        out = np.empty((len(ts), len(FEATURES)), dtype=np.float32)
        st, idf = self.state, self._id
        for i, (t, u, v, a) in enumerate(zip(ts, src, dst, amt, strict=True)):
            out[i] = process(st, t, idf(u), idf(v), a)
        return out

    def warm(self, df: pl.DataFrame) -> None:
        """Fold a time-sorted training-schema frame into the state (no scoring)."""
        if self.uses_graph and df.height:
            self._graph(
                df["timestamp"].dt.epoch("s").to_list(),
                df["src"].to_list(),
                df["dst"].to_list(),
                df["amount_paid_usd"].to_list(),
            )
        if df.height:
            self.last_txn_id = int(df["txn_id"][-1])

    def fold(self, msgs: list[dict]) -> None:
        """Graph-only update (no tabular features, no scoring): for read replicas."""
        if not msgs:
            return
        if self.uses_graph:
            r = self.bundle.usd_rates
            self._graph(
                [m["ts"] for m in msgs],
                [f"{m['from_bank']}:{m['from_account']}" for m in msgs],
                [f"{m['to_bank']}:{m['to_account']}" for m in msgs],
                [m["amount_paid"] / r[m["payment_currency"]] for m in msgs],
            )
        self.last_txn_id = int(msgs[-1]["txn_id"])

    def score_readonly(self, msg: dict) -> tuple[float, np.ndarray]:
        """Score one transfer against the current state without touching it.

        Nothing is inserted and the clock isn't advanced, so edges that a real arrival at
        ``msg['ts']`` would evict still count (the state is at most one batch stale).
        Unknown accounts get ids that are in no structure. ``ts`` is clamped to the
        state's clock so "time since" features stay non-negative.
        """
        from spidr.features.online import featurize

        b = self.bundle
        df = messages_frame([msg], b.usd_rates)
        graph = None
        if self.uses_graph:
            u = self.ids.get(df["src"][0], -1)
            v = self.ids.get(df["dst"][0], -1 if df["src"][0] == df["dst"][0] else -2)
            ts = max(int(msg["ts"]), self.state.now)
            g = featurize(self.state, ts, u, v, float(df["amount_paid_usd"][0]))
            graph = pl.DataFrame([g], schema=FEATURES, orient="row")
        X = feature_frame(df, b.features, b.currencies, graph).to_numpy().astype(np.float32)
        return float(b.booster.inplace_predict(X)[0]), X

    def compact_ids(self) -> int:
        """Forget accounts with no edge left in the window; returns how many were dropped.

        Safe for features: an account with no edge in the window has no entry anywhere in
        the state, so a fresh id for it on return is indistinguishable from the old one.
        """
        f = self.state.full
        live = f.out_cnt.keys() | f.in_cnt.keys()
        before = len(self.ids)
        self.ids = {k: i for k, i in self.ids.items() if i in live}
        self.keys = {i: k for k, i in self.ids.items()}
        return before - len(self.ids)

    # -- scoring -------------------------------------------------------------------
    def featurize(self, msgs: list[dict]) -> np.ndarray:
        """Feature rows for time-ordered messages; each is folded into the state after."""
        b = self.bundle
        df = messages_frame(msgs, b.usd_rates)
        graph = None
        if self.uses_graph:
            g = self._graph(
                df["ts"].to_list(),
                df["src"].to_list(),
                df["dst"].to_list(),
                df["amount_paid_usd"].to_list(),
            )
            graph = pl.DataFrame(g, schema=FEATURES)
        feats = feature_frame(df, b.features, b.currencies, graph)
        if feats.columns != b.feature_names:
            raise ValueError("online feature layout differs from the bundle's")
        self.last_txn_id = int(msgs[-1]["txn_id"])
        return feats.to_numpy().astype(np.float32)

    def score(self, msgs: list[dict]) -> tuple[np.ndarray, np.ndarray]:
        X = self.featurize(msgs)
        return self.bundle.booster.inplace_predict(X), X

    def explain(self, X: np.ndarray, top: int = 5) -> list[list[dict]]:
        """Top TreeSHAP contributions (log-odds) per row. Call for alerts only: it's slow."""
        names = self.bundle.feature_names
        # nthread=1: alerts are scored a few rows at a time, and an OpenMP pool started
        # from a request thread can hang process exit on Windows
        contrib = self.bundle.booster.predict(xgb.DMatrix(X, nthread=1), pred_contribs=True)
        out = []
        for x, c in zip(X, contrib, strict=True):
            order = np.argsort(-np.abs(c[:-1]))[:top]  # last column is the bias
            out.append(
                [
                    {"feature": names[j], "value": float(x[j]), "contribution": float(c[j])}
                    for j in order
                ]
            )
        return out

    # -- snapshots -----------------------------------------------------------------
    def snapshot(self, path: str | Path) -> None:
        """Write state, id map and position atomically (tmp file + rename)."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        blob = (self.state, self.ids, self.next_id, self.last_txn_id, self.offset)
        with tmp.open("wb") as f:
            pickle.dump(blob, f, protocol=pickle.HIGHEST_PROTOCOL)
        tmp.replace(path)

    @classmethod
    def restore(cls, bundle: Bundle, path: str | Path) -> OnlineScorer:
        s = cls(bundle)
        with Path(path).open("rb") as f:
            s.state, s.ids, s.next_id, s.last_txn_id, s.offset = pickle.load(f)
        s.keys = {i: k for k, i in s.ids.items()}
        if s.state.window != bundle.window_h * 3600:
            raise ValueError("snapshot window differs from the bundle's")
        return s
