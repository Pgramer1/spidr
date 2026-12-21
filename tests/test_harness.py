"""End-to-end: synthetic raw files -> harness -> results jsonl -> report."""

import json

import numpy as np
import pytest

from spidr.data.elliptic import N_AGG, N_LOCAL
from spidr.eval import report
from spidr.eval.harness import run_config


def _write_elliptic(root, rng, n_per_step=40):
    feats, classes, edges = [], ["txId,class"], ["txId1,txId2"]
    tx = 1000
    for step in range(1, 50):
        for i in range(n_per_step):
            label = rng.choice(["1", "2", "unknown"], p=[0.15, 0.45, 0.4])
            x = rng.normal(size=N_LOCAL + N_AGG) + (1.5 if label == "1" else 0.0)
            feats.append(",".join(map(str, [tx, step, *x.round(4)])))
            classes.append(f"{tx},{label}")
            if i:
                edges.append(f"{tx - 1},{tx}")
            tx += 1
    (root / "elliptic_txs_features.csv").write_text("\n".join(feats) + "\n")
    (root / "elliptic_txs_classes.csv").write_text("\n".join(classes) + "\n")
    (root / "elliptic_txs_edgelist.csv").write_text("\n".join(edges) + "\n")


def _write_ibm(root, rng, n=1500):
    header = (
        "Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,"
        "Amount Paid,Payment Currency,Payment Format,Is Laundering"
    )
    rows = [header]
    for i in range(n):
        lab = int(rng.random() < 0.1)
        amt = round(float(rng.lognormal(9 if lab else 6, 1)), 2)
        cur, fmt = ("Euro", "ACH") if lab else ("US Dollar", rng.choice(["Cheque", "Wire"]))
        minute = i // 3
        ts = f"2022/09/{1 + minute // 1440:02d} {(minute // 60) % 24:02d}:{minute % 60:02d}"
        rows.append(
            f"{ts},{rng.integers(1, 20):03d},A{rng.integers(0, 300):04X},"
            f"{rng.integers(1, 20):03d},A{rng.integers(0, 300):04X},"
            f"{amt},{cur},{amt},{cur},{fmt},{lab}"
        )
    # one cross-currency pair each way so every currency gets a USD rate
    rows.append("2022/09/01 00:00,001,X1,002,X2,92.00,Euro,100.00,US Dollar,Wire,0")
    rows.append("2022/09/01 00:00,002,X2,001,X1,110.00,US Dollar,100.00,Euro,Wire,0")
    (root / "TEST_Trans.csv").write_text("\n".join(rows) + "\n")


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "README.md").write_text("x\n<!-- results:start -->\n<!-- results:end -->\n")
    return tmp_path


def test_elliptic_and_ibm_end_to_end(workdir):
    rng = np.random.default_rng(0)
    (workdir / "ell").mkdir()
    (workdir / "ibm").mkdir()
    _write_elliptic(workdir / "ell", rng)
    _write_ibm(workdir / "ibm", rng)
    (workdir / "e.yaml").write_text(
        "name: e\ndataset: elliptic\ndata_root: ell\nseeds: [0, 1]\nruns:\n"
        "  - {model: lr, features: local_no_ts}\n"
        "  - {model: xgb, features: all, params: {num_boost_round: 50}}\n"
    )
    (workdir / "i.yaml").write_text(
        "name: i\ndataset: ibm_aml\nvariant: TEST\ndata_root: ibm\nseeds: [0]\nruns:\n"
        "  - {model: xgb, features: tabular, params: {num_boost_round: 50}}\n"
    )

    e_rows = run_config(workdir / "e.yaml")
    assert len(e_rows) == 4
    assert all(r["test_pr_auc"] > 0.5 for r in e_rows)  # signal is easy; random ~0.25
    assert set(e_rows[0]["test_f1_by_step"]) == set(range(35, 50))

    i_rows = run_config(workdir / "i.yaml")
    assert i_rows[0]["test_pr_auc"] > 0.5
    assert i_rows[0]["test_cost_usd"] <= i_rows[0]["test_cost_flag_none_usd"]
    assert (workdir / "data/features/ibm_TEST_base.parquet").exists()
    saved = np.load(workdir / "data/scores/i/xgb_tabular_s0.npz")
    assert saved["test"].shape == (i_rows[0]["test"],)
    assert "test_roc_recall@fpr0.01" in i_rows[0]

    lines = (workdir / "results/e.jsonl").read_text().splitlines()
    assert len(lines) == 4 and json.loads(lines[0])["experiment"] == "e"

    md = report.main()
    assert "Elliptic" in md and "IBM AML (TEST)" in md and "Cost (USD)" in md
    assert "| xgb:all | 2 |" in (workdir / "README.md").read_text()


def test_ibm_graph_features_end_to_end(workdir):
    rng = np.random.default_rng(1)
    (workdir / "ibm").mkdir()
    _write_ibm(workdir / "ibm", rng)
    (workdir / "g.yaml").write_text(
        "name: g\ndataset: ibm_aml\nvariant: TEST\ndata_root: ibm\nseeds: [0]\nruns:\n"
        "  - {model: xgb, features: tabular+graph@24h-cycle, params: {num_boost_round: 30}}\n"
        "  - {model: lr, features: graph@24h}\n"
    )
    rows = run_config(workdir / "g.yaml")
    assert len(rows) == 2
    assert (workdir / "data/features/ibm_TEST_graph_24h.parquet").exists()
    assert "cycle_len" not in rows[0].get("top_features", {})


def test_parse_feature_spec():
    from spidr.data.prepare import parse_feature_spec

    assert parse_feature_spec("tabular") == (["tabular"], 72, [])
    assert parse_feature_spec("tabular+graph@24h-cycle-pair") == (
        ["tabular", "graph"],
        24,
        ["cycle", "pair"],
    )
    with pytest.raises(ValueError):
        parse_feature_spec("tabular+graph-nope")


def test_format_blind_feature_spec_drops_only_format_columns(workdir):
    from spidr.data.prepare import parse_feature_spec, prepare_ibm
    from spidr.features.online import FEATURES

    assert parse_feature_spec("tabular+graph-format") == (["tabular", "graph"], 72, ["format"])
    (workdir / "ibm").mkdir()
    _write_ibm(workdir / "ibm", np.random.default_rng(2), n=300)
    full = prepare_ibm("ibm", "TEST", "tabular+graph@24h")
    blind = prepare_ibm("ibm", "TEST", "tabular+graph@24h-format-cycle")
    assert not any(c.startswith("fmt_") for c in blind.feature_names)
    assert "cycle_len" not in blind.feature_names
    kept = [c for c in full.feature_names if not c.startswith("fmt_") and c != "cycle_len"]
    assert blind.feature_names == kept
    idx = [full.feature_names.index(c) for c in kept]
    np.testing.assert_array_equal(blind.X, full.X[:, idx])
    assert set(FEATURES) - {"cycle_len"} <= set(blind.feature_names)
