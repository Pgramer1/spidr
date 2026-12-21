"""Online scorer vs the offline training pipeline, on a hand-built IBM-schema stream."""

import numpy as np
import polars as pl
import pytest
import xgboost as xgb

from spidr.data.prepare import (
    compute_graph_features,
    feature_frame,
    ibm_currencies,
    load_ibm_frame,
)
from spidr.stream.bundle import Bundle, build_from_frame
from spidr.stream.scorer import OnlineScorer, to_messages

FEATS = "tabular+graph@24h"


def _write(root, n=2400, seed=0):
    """~6 days of transfers among a small, reused account set, so the 24h window evicts."""
    rng = np.random.default_rng(seed)
    rows = [
        "Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,"
        "Amount Paid,Payment Currency,Payment Format,Is Laundering",
        "2022/09/01 00:00,001,X1,002,X2,92.00,Euro,100.00,US Dollar,Wire,0",
        "2022/09/01 00:00,002,X2,001,X1,110.00,US Dollar,100.00,Euro,Wire,0",
    ]
    for i in range(n):
        minute = i * 4 + int(rng.integers(0, 3))
        ts = f"2022/09/{1 + minute // 1440:02d} {(minute // 60) % 24:02d}:{minute % 60:02d}"
        lab = int(rng.random() < 0.08)
        amt = round(float(rng.lognormal(9 if lab else 6, 1)), 2)
        cur, fmt = ("Euro", "ACH") if lab else ("US Dollar", str(rng.choice(["Cheque", "Wire"])))
        u, v = rng.integers(0, 120, size=2)
        rows.append(
            f"{ts},{1 + u % 5:03d},A{u:04X},{1 + v % 5:03d},A{v:04X},{amt},{cur},{amt},{cur},{fmt},{lab}"
        )
    (root / "TEST_Trans.csv").write_text("\n".join(rows) + "\n")


@pytest.fixture(scope="module")
def setup(tmp_path_factory):
    root = tmp_path_factory.mktemp("stream")
    _write(root)
    df = load_ibm_frame(root, "TEST", cache_dir=root / "features")
    graph = compute_graph_features(df, 24)
    offline = feature_frame(df, FEATS, ibm_currencies(df), graph).to_numpy().astype(np.float32)
    cfg = {"features": FEATS, "params": {"num_boost_round": 40, "device": "cpu"}}
    return df, offline, build_from_frame(df, graph, cfg)


def _replay(bundle, df, start, batch=7, scorer=None):
    """Warm on rows before ``start``, then score the rest in micro-batches."""
    s = scorer or OnlineScorer(bundle)
    if scorer is None:
        s.warm(df[:start])
    msgs = to_messages(df[start:])
    X, sc = [], []
    for i in range(0, len(msgs), batch):
        p, x = s.score(msgs[i : i + batch])
        X.append(x)
        sc.append(p)
    return s, np.vstack(X), np.concatenate(sc)


def test_online_rows_equal_offline_rows(setup):
    df, offline, bundle = setup
    start = int((df["split"] == "test").arg_true()[0])
    _, X, scores = _replay(bundle, df, start)
    np.testing.assert_array_equal(X, offline[start:])  # NaN == NaN here
    np.testing.assert_allclose(scores, bundle.booster.inplace_predict(offline[start:]), rtol=1e-6)
    assert bundle.feature_names[0] == "log_amount_paid_usd" and "cycle_len" in bundle.feature_names


def test_window_evicts_and_compaction_keeps_features(setup):
    df, offline, bundle = setup
    start = df.height // 2
    s = OnlineScorer(bundle)
    s.warm(df[:start])
    assert s.state.n_edges() < start  # 24h window over ~3 days of history
    dropped = s.compact_ids()
    assert dropped > 0 and len(s.ids) < s.next_id
    _, X, _ = _replay(bundle, df, start, scorer=s)
    np.testing.assert_array_equal(X, offline[start:])


def test_snapshot_restore_resumes_exactly(setup, tmp_path):
    df, offline, bundle = setup
    start, mid = df.height // 3, 2 * df.height // 3
    s = OnlineScorer(bundle)
    s.warm(df[:start])
    _replay(bundle, df[:mid], start, scorer=s)
    s.offset = 41
    s.snapshot(tmp_path / "snap.pkl")
    r = OnlineScorer.restore(bundle, tmp_path / "snap.pkl")
    assert (r.offset, r.last_txn_id) == (41, int(df["txn_id"][mid - 1]))
    _, X, _ = _replay(bundle, df, mid, scorer=r)
    np.testing.assert_array_equal(X, offline[mid:])


def test_bundle_round_trip_and_alert_explanations(setup, tmp_path):
    df, offline, bundle = setup
    bundle.save(tmp_path / "b")
    b2 = Bundle.load(tmp_path / "b")
    assert b2.feature_names == bundle.feature_names and b2.thresholds == bundle.thresholds
    np.testing.assert_allclose(
        b2.booster.inplace_predict(offline), bundle.booster.inplace_predict(offline), rtol=1e-6
    )
    assert set(bundle.thresholds) == {"1%", "0.1%"}
    assert bundle.usd_rates["US Dollar"] == pytest.approx(1.0)
    assert bundle.usd_rates["Euro"] == pytest.approx((0.92 + 100 / 110) / 2)  # the two pair rows
    s = OnlineScorer(b2)
    x = offline[-3:]
    ex = s.explain(x)
    # TreeSHAP is additive: all contributions + bias = the raw margin
    margin = b2.booster.predict(xgb.DMatrix(x), output_margin=True)
    full = b2.booster.predict(xgb.DMatrix(x), pred_contribs=True)
    np.testing.assert_allclose(full.sum(axis=1), margin, rtol=1e-4, atol=1e-4)
    assert len(ex) == 3 and len(ex[0]) == 5
    assert abs(ex[0][0]["contribution"]) >= abs(ex[0][-1]["contribution"])


def test_messages_carry_labels_but_scorer_ignores_them(setup):
    df, _, bundle = setup
    msgs = to_messages(df[-20:])
    assert "is_laundering" in msgs[0] and isinstance(msgs[0]["ts"], int)
    flipped = [m | {"is_laundering": 1 - m["is_laundering"]} for m in msgs]
    a = OnlineScorer(bundle)
    a.warm(df[:-20])
    b = OnlineScorer(bundle)
    b.warm(df[:-20])
    np.testing.assert_array_equal(a.score(msgs)[0], b.score(flipped)[0])
    assert pl.Series(msgs[0].keys()).is_in(["attempt_id"]).sum() == 0  # null labels dropped


def test_fold_matches_featurize_state_and_readonly_score_changes_nothing(setup):
    import copy

    df, offline, bundle = setup
    start = df.height // 2
    a, b = OnlineScorer(bundle), OnlineScorer(bundle)
    a.warm(df[:start])
    b.warm(df[:start])
    msgs = to_messages(df[start : start + 200])
    a.fold(msgs)  # replica path
    b.featurize(msgs)  # processor path
    assert a.state.n_edges() == b.state.n_edges() and a.last_txn_id == b.last_txn_id
    nxt = to_messages(df[start + 200 : start + 201])[0]
    before = copy.deepcopy((a.state.full.out_cnt, a.state.out_cp, a.ids, a.state.now))
    s1, x1 = a.score_readonly(nxt)
    s2, _ = a.score_readonly(nxt)
    assert s1 == s2  # deterministic
    assert (a.state.full.out_cnt, a.state.out_cp, a.ids, a.state.now) == before  # untouched
    same = nxt | {"ts": a.state.now}  # on the state's clock nothing would be evicted, so
    _, x_ro = a.score_readonly(same)  # read-only == the features of a real arrival
    x_real = copy.deepcopy(a).featurize([same])
    np.testing.assert_array_equal(x_ro, x_real)
    unknown = nxt | {"from_account": "NEW1", "to_account": "NEW2"}
    s3, x3 = a.score_readonly(unknown)
    assert 0 <= s3 <= 1 and len(a.ids) == len(before[2])
