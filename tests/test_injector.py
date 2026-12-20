from datetime import datetime, timedelta

import numpy as np
import polars as pl
import pytest

from spidr.eval.metrics import time_to_detection
from spidr.features.online import FEATURES, replay
from spidr.synth.injector import PATTERNS, RING_ID_OFFSET, RingSpec, inject, topology

T0 = datetime(2022, 9, 1)


def _background(seed: int = 0, n: int = 4000, n_acc: int = 300) -> pl.DataFrame:
    """Tiny IBM-schema stream over 6 days with one native attempt per pattern in train."""
    rng = np.random.default_rng(seed)
    mins = np.sort(rng.integers(0, 6 * 24 * 60, n))
    acc = [f"{1 + i % 3}:A{i:04d}" for i in range(n_acc)]
    src = rng.integers(0, n_acc, n)
    dst = (src + rng.integers(1, n_acc, n)) % n_acc
    usd = rng.lognormal(7, 1, n)
    cur = rng.choice(["US Dollar", "Euro"], n)
    rate = np.where(cur == "Euro", 0.9, 1.0)
    rows = {
        "timestamp": [T0 + timedelta(minutes=int(m)) for m in mins],
        "src": [acc[i] for i in src],
        "dst": [acc[i] for i in dst],
        "amount_paid_usd": usd,
        "amount_received_usd": usd,
        "amount_paid": usd * rate,
        "amount_received": usd * rate,
        "payment_currency": cur,
        "receiving_currency": cur,
        "payment_format": rng.choice(["ACH", "Cheque", "Credit Card", "Wire"], n),
        "is_laundering": np.zeros(n, dtype=np.int8),
        "attempt_id": [None] * n,
        "pattern": [None] * n,
    }
    df = pl.DataFrame(rows, schema_overrides={"attempt_id": pl.Int64, "pattern": pl.Utf8})
    # native attempts: 6 laundering transfers each, early in the stream (train period)
    lab = df["is_laundering"].to_numpy().copy()
    att = [None] * n
    pat = [None] * n
    for k, p in enumerate(PATTERNS):
        for j in range(6):
            i = 10 + k * 50 + j * 5
            lab[i], att[i], pat[i] = 1, k, p
    df = df.with_columns(
        is_laundering=pl.Series(lab, dtype=pl.Int8),
        attempt_id=pl.Series(att, dtype=pl.Int64),
        pattern=pl.Series(pat, dtype=pl.Utf8),
    )
    q = np.searchsorted(mins, [int(0.6 * 6 * 1440), int(0.8 * 6 * 1440)])
    split = np.array(["train"] * n, dtype=object)
    split[q[0] : q[1]] = "val"
    split[q[1] :] = "test"
    return df.with_columns(
        txn_id=pl.int_range(n, dtype=pl.UInt32),
        split=pl.Series(split.astype(str)),
        from_bank=pl.col("src").str.split(":").list.first().cast(pl.Int64),
        from_account=pl.col("src").str.split(":").list.last(),
        to_bank=pl.col("dst").str.split(":").list.first().cast(pl.Int64),
        to_account=pl.col("dst").str.split(":").list.last(),
    )


def _degrees(n_acc, edges):
    out_d, in_d = np.zeros(n_acc, int), np.zeros(n_acc, int)
    for s, d, _ in edges:
        out_d[s] += 1
        in_d[d] += 1
    return out_d, in_d


@pytest.mark.parametrize("n", [4, 9])
def test_topologies(n):
    rng = np.random.default_rng(0)
    for p in PATTERNS:
        n_acc, edges = topology(p, n, rng)
        assert all(s != d for s, d, _ in edges), p  # no self-transfers
        assert {x for s, d, _ in edges for x in (s, d)} == set(range(n_acc)), p  # all used
    n_acc, e = topology("CYCLE", n, rng)
    out_d, in_d = _degrees(n_acc, e)
    assert (out_d == 1).all() and (in_d == 1).all()
    nxt = {s: d for s, d, _ in e}
    x, seen = 0, []
    for _ in range(n_acc):
        seen.append(x)
        x = nxt[x]
    assert x == 0 and len(set(seen)) == n_acc  # one closed loop through every account
    n_acc, e = topology("FAN-IN", n, rng)
    out_d, in_d = _degrees(n_acc, e)
    assert (in_d > 0).sum() == 1 and in_d.max() == n  # a single sink
    n_acc, e = topology("FAN-OUT", n, rng)
    out_d, in_d = _degrees(n_acc, e)
    assert (out_d > 0).sum() == 1 and out_d.max() == n
    n_acc, e = topology("SCATTER-GATHER", n, rng)
    out_d, in_d = _degrees(n_acc, e)
    mules = range(2, n_acc)
    assert all(out_d[m] == 1 and in_d[m] == 1 for m in mules)
    assert out_d[0] == in_d[1] == n_acc - 2
    first = {d: st for s, d, st in e if s == 0}
    assert all(st > first[s] for s, d, st in e if d == 1)  # gather happens after scatter


def test_inject_is_deterministic_and_well_formed():
    bg = _background()
    specs = [RingSpec(p, count=2, camouflage=1) for p in PATTERNS]
    a, rings = inject(bg, specs, seed=3)
    b, _ = inject(bg, specs, seed=3)
    c, _ = inject(bg, specs, seed=4)
    assert a.equals(b) and not a.equals(c)

    assert a["txn_id"].to_list() == list(range(a.height))
    assert a["timestamp"].is_sorted()
    inj = a.filter(pl.col("injected"))
    laund = inj.filter(pl.col("is_laundering") == 1)
    assert laund.height == sum(r.n_transfers for r in rings)
    assert (laund["attempt_id"] >= RING_ID_OFFSET).all()
    camo = inj.filter(pl.col("is_laundering") == 0)
    assert camo.height == sum(len(r.accounts) for r in rings)
    assert camo["attempt_id"].is_null().all()
    test = bg.filter(pl.col("split") == "test")["timestamp"]
    for r in rings:  # inside the test period, own accounts, no native laundering accounts
        assert test.min() <= r.formation_start <= r.formation_end <= test.max()
    accs = [x for r in rings for x in r.accounts]
    assert len(accs) == len(set(accs))
    native = bg.filter(pl.col("is_laundering") == 1)
    assert not set(accs) & (set(native["src"]) | set(native["dst"]))
    # background rows untouched
    assert (
        a.filter(~pl.col("injected"))
        .drop("txn_id")
        .equals(bg.with_columns(injected=pl.lit(False)).drop("txn_id"))
    )


def test_r1_features_flag_planted_cycle_and_fan_in():
    rng = np.random.default_rng(0)
    n_bg, n_acc = 2000, 400
    ts = np.sort(rng.integers(0, 48 * 3600, n_bg))
    src = rng.integers(10, n_acc, n_bg)
    dst = (src + rng.integers(1, n_acc - 10, n_bg)) % n_acc
    dst = np.where(dst < 10, dst + 10, dst)
    events = list(zip(ts, src, dst, np.full(n_bg, 100.0), [None] * n_bg, strict=True))
    base = 24 * 3600
    cycle = [(0, 1), (1, 2), (2, 3), (3, 0)]  # accounts 0..3, one hop every 30 min
    events += [(base + 1800 * i, u, v, 5000.0, "cycle") for i, (u, v) in enumerate(cycle)]
    fan = [(4 + i, 9) for i in range(5)]  # five senders -> sink 9, one every 10 min
    events += [(base + 600 * i, u, v, 900.0, "fan") for i, (u, v) in enumerate(fan)]
    events.sort(key=lambda e: e[0])
    t, s, d, a, ring = (np.array(x) for x in zip(*events, strict=True))
    X = replay(t, s, d, a, 72 * 3600)
    f = {name: X[:, i] for i, name in enumerate(FEATURES)}

    is_cyc, is_fan = ring == "cycle", ring == "fan"
    assert f["cycle_len"][is_cyc][-1] == 4  # the closing hop sees the 4-cycle
    assert (f["cycle_len"][is_cyc][:-1] == 0).all()
    assert list(f["v_in_uniq"][is_fan]) == [0, 1, 2, 3, 4]  # sink's distinct senders so far

    flagged = (f["cycle_len"] > 0) | (f["v_in_uniq"] >= 3)
    ids = [r if r is not None else None for r in ring]
    ttd = time_to_detection(ids, t, flagged & (ring != None))  # noqa: E711
    assert ttd["cycle"] == 3 * 1800  # flagged on the closing (4th) hop
    assert ttd["fan"] == 3 * 600  # flagged once the sink has 3 earlier senders
