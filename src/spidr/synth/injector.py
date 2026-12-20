"""Plant laundering rings with known shape, size, speed and camouflage into a transfer stream.

Rings are built from *templates*: for each ring a native IBM AML attempt of the same
pattern (from the train period) supplies the number of transfers, the duration and the
amount scale, unless a knob overrides them. Ring members are **hijacked existing
accounts** (active in the injection period, never in a native laundering attempt), so
they keep their own normal traffic, as real mule accounts do.

Topologies follow the AMLworld pattern names:
FAN-OUT, FAN-IN, CYCLE, SCATTER-GATHER, GATHER-SCATTER, STACK, BIPARTITE, RANDOM.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np
import polars as pl

PATTERNS = [
    "FAN-OUT",
    "FAN-IN",
    "CYCLE",
    "SCATTER-GATHER",
    "GATHER-SCATTER",
    "STACK",
    "BIPARTITE",
    "RANDOM",
]
RING_ID_OFFSET = 1_000_000  # injected attempt_ids start here (native ids are < 10k)


@dataclass
class RingSpec:
    """One family of rings to inject. ``None`` knobs come from a native template."""

    pattern: str
    count: int = 1
    n_transfers: int | None = None
    duration_h: float | None = None
    payment_format: str = "ACH"  # or "background": sampled from normal traffic
    camouflage: int = 0  # extra normal-looking transfers per ring member
    structuring: bool = False  # amounts just under 10k USD
    scenario: str = "default"


@dataclass
class Ring:
    attempt_id: int
    pattern: str
    scenario: str
    accounts: list[str]
    formation_start: datetime
    formation_end: datetime
    n_transfers: int
    knobs: dict = field(default_factory=dict)


def topology(pattern: str, n: int, rng: np.random.Generator) -> tuple[int, list[tuple]]:
    """(number of accounts, edges as (src_idx, dst_idx, stage)) for a ring of ~n transfers.

    Stages order the money flow: stage s happens before stage s + 1.
    """
    n = max(int(n), 2)
    if pattern == "FAN-OUT":
        return n + 1, [(0, i + 1, 0) for i in range(n)]
    if pattern == "FAN-IN":
        return n + 1, [(i + 1, 0, 0) for i in range(n)]
    if pattern == "CYCLE":
        return n, [(i, (i + 1) % n, i) for i in range(n)]
    if pattern == "RANDOM":  # a random walk that never repeats an edge back-to-back
        k = max(2, n - rng.integers(0, max(1, n // 3)))
        walk = [0]
        for _ in range(n):
            nxt = int(rng.integers(0, k - 1))
            walk.append(nxt if nxt < walk[-1] else nxt + 1)
        label = {x: i for i, x in enumerate(dict.fromkeys(walk))}  # only visited accounts
        return len(label), [(label[walk[i]], label[walk[i + 1]], i) for i in range(n)]
    if pattern == "SCATTER-GATHER":  # source -> k mules -> sink
        k = max(1, n // 2)
        edges = [(0, i + 2, 0) for i in range(k)] + [(i + 2, 1, 1) for i in range(k)]
        return k + 2, edges
    if pattern == "GATHER-SCATTER":  # k_in sources -> hub -> k_out destinations
        k_in = max(1, n // 2)
        k_out = max(1, n - k_in)
        edges = [(i + 1, 0, 0) for i in range(k_in)]
        edges += [(0, k_in + 1 + j, 1) for j in range(k_out)]
        return 1 + k_in + k_out, edges
    if pattern == "STACK":  # three layers, every node forwards to one node of the next layer
        w = max(2, n // 2)
        edges = []
        for layer in range(2):
            nxt = rng.permutation(w)
            edges += [(layer * w + i, (layer + 1) * w + int(nxt[i]), layer) for i in range(w)]
        return 3 * w, edges
    if pattern == "BIPARTITE":  # set A -> set B, every account used at least once
        a = max(1, (3 * n) // 4)
        perm = rng.permutation(a)
        edges = [(i, a + int(perm[i]), 0) for i in range(a)]
        while len(edges) < n:
            edges.append((int(rng.integers(0, a)), a + int(rng.integers(0, a)), 0))
        return 2 * a, edges
    raise ValueError(f"unknown pattern {pattern!r}")


def native_templates(df: pl.DataFrame, period: str = "train") -> pl.DataFrame:
    """Per native attempt (first transfer in ``period``): pattern, size, duration, amount."""
    a = df.filter(pl.col("attempt_id").is_not_null())
    first = a.group_by("attempt_id").agg(pl.col("split").first())
    keep = first.filter(pl.col("split") == period)["attempt_id"]
    return (
        a.filter(pl.col("attempt_id").is_in(keep.implode()))
        .group_by("attempt_id", "pattern")
        .agg(
            n=pl.len(),
            duration_h=(pl.col("timestamp").max() - pl.col("timestamp").min()).dt.total_minutes()
            / 60,
            amount_usd=pl.col("amount_paid_usd").median(),
            currency=pl.col("payment_currency").first(),
        )
        .sort("attempt_id")
    )


def _rates(df: pl.DataFrame) -> dict[str, float]:
    """Currency units per USD, recovered from the frame's own USD conversion."""
    r = df.group_by("payment_currency").agg(
        rate=(pl.col("amount_paid") / pl.col("amount_paid_usd")).median()
    )
    return dict(zip(r["payment_currency"], r["rate"], strict=True))


def inject(
    background: pl.DataFrame,
    specs: list[RingSpec],
    seed: int = 0,
    period: str = "test",
) -> tuple[pl.DataFrame, list[Ring]]:
    """Return (background + injected transfers, rings), re-sorted with fresh ``txn_id``s.

    Rings start and finish inside ``period``. Each ring uses its own accounts.
    Columns added: ``injected`` (bool). Injected laundering transfers carry the ring's
    ``attempt_id`` (>= RING_ID_OFFSET) and ``pattern``; camouflage transfers are labelled 0.
    """
    rng = np.random.default_rng(seed)
    templates = native_templates(background)
    rates = _rates(background)
    per = background.filter(pl.col("split") == period)
    t0, t1 = per["timestamp"].min(), per["timestamp"].max()
    span_h = (t1 - t0).total_seconds() / 3600

    bad = background.filter(pl.col("is_laundering") == 1)
    banned = set(bad["src"]) | set(bad["dst"])
    active = np.array(sorted((set(per["src"]) | set(per["dst"])) - banned))
    order = rng.permutation(len(active))
    next_acc = 0

    bg_sample = per.filter(pl.col("is_laundering") == 0).sample(
        n=min(200_000, per.height), seed=seed
    )
    bg_fmt = bg_sample["payment_format"].to_numpy()
    bg_amt = bg_sample["amount_paid_usd"].to_numpy()
    bg_cur = bg_sample["payment_currency"].to_numpy()

    rows: list[dict] = []
    rings: list[Ring] = []
    for spec in specs:
        pool = templates.filter(pl.col("pattern") == spec.pattern)
        if pool.height == 0:
            raise ValueError(f"no native template for {spec.pattern}")
        for _ in range(spec.count):
            tpl = pool.row(int(rng.integers(0, pool.height)), named=True)
            n = spec.n_transfers or tpl["n"]
            dur = spec.duration_h if spec.duration_h is not None else tpl["duration_h"]
            dur = float(min(dur, span_h - 1.0))
            n_acc, edges = topology(spec.pattern, n, rng)
            if next_acc + n_acc > len(active):
                raise ValueError("ran out of quiet accounts to hijack")
            accs = list(active[order[next_acc : next_acc + n_acc]])
            next_acc += n_acc
            start = t0 + _hours(rng.uniform(0, span_h - dur - 0.5))
            n_stage = max(e[2] for e in edges) + 1
            currency = tpl["currency"]
            base = float(tpl["amount_usd"]) * float(rng.lognormal(0, 0.3))
            aid = RING_ID_OFFSET + len(rings)
            times = []
            for s, d, stage in edges:
                frac = (stage + rng.uniform()) / n_stage
                ts = _minute(start + _hours(frac * dur))
                times.append(ts)
                if spec.structuring:
                    usd = float(rng.uniform(8_000, 9_999))
                else:
                    usd = base * 0.97**stage * float(rng.uniform(0.9, 1.1))
                fmt = (
                    spec.payment_format
                    if spec.payment_format != "background"
                    else str(bg_fmt[rng.integers(0, len(bg_fmt))])
                )
                rows.append(
                    _row(
                        accs[s],
                        accs[d],
                        ts,
                        usd,
                        currency,
                        fmt,
                        1,
                        aid,
                        spec.pattern,
                        period,
                        rates,
                    )
                )
            end = max(times)
            for acc in accs:  # camouflage: ordinary-looking transfers by ring members
                for _ in range(spec.camouflage):
                    j = int(rng.integers(0, len(bg_amt)))
                    ts = _minute(start + _hours(rng.uniform(0, max(dur, 0.1))))
                    other = str(active[rng.integers(0, len(active))])
                    src, dst = (acc, other) if rng.uniform() < 0.5 else (other, acc)
                    rows.append(
                        _row(
                            src,
                            dst,
                            ts,
                            float(bg_amt[j]),
                            str(bg_cur[j]),
                            str(bg_fmt[j]),
                            0,
                            None,
                            None,
                            period,
                            rates,
                        )
                    )
            rings.append(
                Ring(
                    aid,
                    spec.pattern,
                    spec.scenario,
                    accs,
                    min(times),
                    end,
                    len(edges),
                    knobs={
                        "duration_h": dur,
                        "n": n,
                        "payment_format": spec.payment_format,
                        "camouflage": spec.camouflage,
                        "structuring": spec.structuring,
                    },
                )
            )

    inj = pl.DataFrame(rows, schema_overrides={"attempt_id": pl.Int64, "pattern": pl.Utf8})
    bg = background.with_columns(injected=pl.lit(False))
    inj = inj.with_columns(injected=pl.lit(True), txn_id=pl.lit(0, bg["txn_id"].dtype))
    inj = inj.select(bg.columns).cast(dict(bg.schema))
    out = (
        pl.concat([bg, inj])
        .with_row_index("_order")
        .sort(["timestamp", "injected", "_order"])  # background keeps its own tie order
        .drop("_order")
        .with_columns(txn_id=pl.int_range(pl.len(), dtype=bg["txn_id"].dtype))
    )
    return out, rings


def _hours(h: float) -> timedelta:
    return timedelta(hours=float(h))


def _minute(ts: datetime) -> datetime:
    return ts.replace(second=0, microsecond=0)


def _row(src, dst, ts, usd, currency, fmt, label, aid, pattern, split, rates) -> dict:
    fb, fa = src.split(":", 1)
    tb, ta = dst.split(":", 1)
    amount = usd * rates.get(currency, 1.0)
    return {
        "timestamp": ts,
        "from_bank": fb,
        "from_account": fa,
        "to_bank": tb,
        "to_account": ta,
        "amount_received": amount,
        "receiving_currency": currency,
        "amount_paid": amount,
        "payment_currency": currency,
        "payment_format": fmt,
        "is_laundering": label,
        "src": src,
        "dst": dst,
        "attempt_id": aid,
        "pattern": pattern,
        "split": split,
        "amount_paid_usd": usd,
        "amount_received_usd": usd,
    }
