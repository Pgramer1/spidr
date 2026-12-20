"""Loader tests on tiny hand-written fixtures in the real files' formats."""

import numpy as np
import pytest

from spidr.data.elliptic import N_AGG, N_LOCAL, load_elliptic
from spidr.data.ibm_aml import (
    add_usd_amounts,
    attach_attempts,
    estimate_usd_rates,
    load_transactions,
    parse_patterns,
)

TRANS_CSV = """\
Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,Amount Paid,Payment Currency,Payment Format,Is Laundering
2022/09/01 00:20,010,8000EBD30,010,8000EBD30,3697.34,US Dollar,3697.34,US Dollar,Reinvestment,0
2022/09/01 00:06,021174,800737690,012,80011F990,2848.96,Euro,2848.96,Euro,ACH,1
2022/09/01 00:06,021174,800737690,0020,80020C5B0,920.00,Euro,1000.00,US Dollar,ACH,1
2022/09/01 00:15,012,80011F990,021174,800737690,1100.00,US Dollar,1000.00,Euro,Wire,0
2022/09/01 00:20,1,ABC,2,DEF,50.00,Euro,46.00,Euro,Cash,0
"""

PATTERNS = """\
BEGIN LAUNDERING ATTEMPT - FAN-OUT:  Max 16-degree Fan-Out
2022/09/01 00:06,021174,800737690,012,80011F990,2848.96,Euro,2848.96,Euro,ACH,1
2022/09/01 00:06,021174,800737690,0020,80020C5B0,920.00,Euro,1000.00,US Dollar,ACH,1
END LAUNDERING ATTEMPT - FAN-OUT

BEGIN LAUNDERING ATTEMPT - CYCLE:  Max 2 hops
2022/09/01 00:15,012,80011F990,021174,800737690,1100.00,US Dollar,1000.00,Euro,Wire,0
END LAUNDERING ATTEMPT - CYCLE
"""


@pytest.fixture
def aml_dir(tmp_path):
    (tmp_path / "TEST_Trans.csv").write_text(TRANS_CSV)
    (tmp_path / "TEST_Patterns.txt").write_text(PATTERNS)
    return tmp_path


def test_load_transactions_sorted_with_tiebreak(aml_dir):
    df = load_transactions(aml_dir, "TEST")
    assert df["txn_id"].to_list() == list(range(5))
    assert df["timestamp"].is_sorted()
    # two 00:06 rows keep file order; bank leading zeros stripped
    assert df["src"][0] == "21174:800737690" and df["dst"][1] == "20:80020C5B0"
    assert df["is_laundering"].sum() == 2


def test_usd_rates_and_conversion(aml_dir):
    df = load_transactions(aml_dir, "TEST")
    rates = estimate_usd_rates(df)
    # Euro rate is the median of 920/1000 (USD->EUR) and 1000/1100 (EUR->USD)
    assert rates["Euro"] == pytest.approx(np.median([0.92, 1000 / 1100]))
    out = add_usd_amounts(df, rates)
    usd_row = out.filter(out["payment_currency"] == "US Dollar").row(0, named=True)
    assert usd_row["amount_paid_usd"] == usd_row["amount_paid"]
    with pytest.raises(ValueError):
        add_usd_amounts(df, {"US Dollar": 1.0})


def test_patterns_parse_and_attach(aml_dir):
    attempts = parse_patterns(aml_dir / "TEST_Patterns.txt")
    assert [(a.pattern, len(a.rows)) for a in attempts] == [("FAN-OUT", 2), ("CYCLE", 1)]
    assert attempts[0].detail == "Max 16-degree Fan-Out"
    df = attach_attempts(load_transactions(aml_dir, "TEST"), attempts)
    assert df.height == 5
    assert df["attempt_id"].to_list() == [0, 0, 1, None, None]
    assert df["pattern"].to_list()[:3] == ["FAN-OUT", "FAN-OUT", "CYCLE"]


def test_load_elliptic(tmp_path):
    rng = np.random.default_rng(0)
    ids = [101, 102, 103, 104]
    steps = [1, 1, 2, 2]
    rows = [
        [i, t, *rng.normal(size=N_LOCAL + N_AGG).round(4)] for i, t in zip(ids, steps, strict=True)
    ]
    (tmp_path / "elliptic_txs_features.csv").write_text(
        "\n".join(",".join(map(str, r)) for r in rows) + "\n"
    )
    (tmp_path / "elliptic_txs_classes.csv").write_text(
        "txId,class\n101,1\n102,2\n103,unknown\n104,2\n"
    )
    (tmp_path / "elliptic_txs_edgelist.csv").write_text("txId1,txId2\n101,102\n103,104\n")

    d = load_elliptic(tmp_path)
    assert d.x_local.shape == (4, 94) and d.x_agg.shape == (4, 72)
    assert d.y.tolist() == [1, 0, -1, 0]
    assert d.edge_index.tolist() == [[0, 2], [1, 3]]
    assert (d.x_local[:, 0] == d.time_step).all()
    assert d.labeled.sum() == 3


def test_tail_start_detects_low_volume_end():
    import datetime as dt

    import polars as pl

    from spidr.data.prepare import tail_start

    days = [dt.datetime(2022, 9, d) for d in range(1, 11)]
    counts = [1000] * 7 + [3, 2, 1]
    ts = pl.Series("timestamp", [d for d, c in zip(days, counts, strict=True) for _ in range(c)])
    assert tail_start(ts) == dt.date(2022, 9, 8)
    assert tail_start(pl.Series("timestamp", days)) is None
