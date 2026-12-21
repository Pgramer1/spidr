import json
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import polars as pl
import yaml

from spidr.data.prepare import Prepared
from spidr.data.splits import Split
from spidr.eval import robustness as rb
from spidr.synth import stress

XGB = {"num_boost_round": 40, "device": "cpu"}


def _stream(n=4000, seed=0) -> Prepared:
    rng = np.random.default_rng(seed)
    ts = (np.arange(n) * 60 + 1_662_000_000).astype(np.int64)  # one transfer a minute
    y = (rng.random(n) < 0.06).astype(int)
    pos = np.nonzero(y)[0]
    pattern = np.full(n, "", dtype=object)
    attempt = np.full(n, -1)
    for i, j in enumerate(pos):  # attempts of 3 consecutive positives, alternating patterns
        pattern[j] = ["CYCLE", "FAN-IN", ""][(i // 3) % 3]
        attempt[j] = i // 3 if pattern[j] else -1
    X = rng.normal(size=(n, 4)).astype(np.float32)
    X[:, 0] += 2.5 * y
    X[:, 1] += 2.5 * (pattern == "CYCLE")  # a cue only CYCLE has
    idx = np.arange(n)
    split = Split(idx < 0.6 * n, (idx >= 0.6 * n) & (idx < 0.8 * n), idx >= 0.8 * n)
    meta = {"ts": ts, "pattern": pattern.astype(str), "attempt_id": attempt}
    return Prepared(X, y, split, ["a", "b", "c", "d"], meta)


def test_hold_out_removes_only_that_patterns_labels_from_train_and_val():
    d = _stream()
    ho = rb.hold_out(d, "CYCLE")
    cyc = (d.y == 1) & (d.meta["pattern"] == "CYCLE")
    assert not (ho.split.train & cyc).any() and not (ho.split.val & cyc).any()
    assert (ho.split.train | cyc).sum() == (d.split.train | cyc).sum()
    assert np.array_equal(ho.split.test, d.split.test)
    assert ho.X is d.X and ho.y is d.y  # same stream: nothing dropped from features


def test_held_out_model_cannot_see_held_out_labels():
    ho = rb.hold_out(_stream(), "CYCLE")
    s1, _ = rb.fit_and_score("xgb", XGB, 0, ho)
    y2 = ho.y.copy()
    y2[ho.meta["pattern"] == "CYCLE"] = 0  # relabel the held-out transfers, same masks
    s2, _ = rb.fit_and_score("xgb", XGB, 0, replace(ho, y=y2))
    np.testing.assert_array_equal(s1, s2)


def test_decay_windows_cover_the_test_period():
    d = _stream()
    s = d.X[:, 0]
    thr = rb.val_thresholds(d.y[d.split.val], s[d.split.val])
    rows = rb.decay(d, s, thr, window_h=3)
    assert sum(r["n"] for r in rows) == d.split.test.sum()  # every window here has positives
    assert [r["start_h"] for r in rows] == [0, 3, 6, 9, 12]  # 800 test minutes
    assert all(0 <= r["fpr@1%"] <= 0.05 and r["pr_auc"] > 0.5 for r in rows)


def test_run_end_to_end_and_resumes(tmp_path, monkeypatch):
    d, li = _stream(), _stream(n=5000, seed=1)
    monkeypatch.setattr(rb, "prepare_ibm", lambda root, v, f: d if v == "HI" else li)
    (tmp_path / "results").mkdir()
    (tmp_path / "results/r0_elliptic.jsonl").write_text(
        json.dumps({"label": "XGB", "test_f1_by_step": {"35": 0.8, "42": 0.9, "43": 0.1}}) + "\n"
    )
    cfg = tmp_path / "x.yaml"
    cfg.write_text(
        "name: x\nvariant: HI\nshift_variant: LI\ndata_root: none\nwindow_h: 4\n"
        "holdout_patterns: [CYCLE]\nseeds: [0]\nmodels:\n"
        "  - {model: xgb, features: f, label: XGB, rung: R1,"
        " params: {num_boost_round: 40, device: cpu}}\n"
    )
    res = rb.run(cfg, tmp_path / "results")
    (row,) = res["runs"]
    assert row["shift"]["target_test"]["n"] == li.split.test.sum()
    ho = row["holdout"]["CYCLE"]
    assert ho["seen"]["transfers"] == ho["held_out"]["transfers"] > 0
    # CYCLE's own cue is only learnable from CYCLE labels
    assert ho["held_out"]["transfer_recall@1%"] <= ho["seen"]["transfer_recall@1%"]
    (sd,) = res["elliptic_shutdown"]
    assert np.isclose(sd["f1_steps_35_42"], 0.85) and np.isclose(sd["f1_steps_43_49"], 0.1)

    table = rb.robustness_table(tmp_path / "results", name="x")
    r1 = next(line for line in table.splitlines() if line.startswith("| R1 |"))
    assert "CYCLE R@1% seen → held out" in table and r1.count("—") == 0
    assert "| XGB | 1 | 0.850 ± 0.000 | 0.100 ± 0.000 |" in table

    monkeypatch.setattr(rb, "run_one", lambda *a: (_ for _ in ()).throw(AssertionError))
    assert len(rb.run(cfg, tmp_path / "results")["runs"]) == 1  # resumed, nothing rerun


def test_stress_summary_at_matched_test_fpr():
    from spidr.eval.metrics import threshold_at_fpr
    from spidr.synth.stress import ring_table, summarise

    d = _stream()
    s, te = d.X[:, 0] + 3.0 * d.split.test, d.split.test  # test scores drift up vs val
    thr = rb.val_thresholds(d.y[d.split.val], s[d.split.val])
    thr = {k: thr[k] for k in ("1%", "0.1%")}
    thr |= {f"test {k}": threshold_at_fpr(d.y[te], s[te], f) for k, f in rb.FPRS.items()}
    out = summarise(ring_table(d, s, thr), ["pattern"], list(thr)).to_dicts()
    for row in out:  # the drifted val threshold flags everything; the matched one doesn't
        assert row["recall_k1@1%"] == 1.0
        assert row["recall_k1@test 1%"] <= row["recall_k1@1%"]
    neg = te & (d.y == 0)
    assert (s[neg] > thr["1%"]).mean() > 0.5 and (s[neg] > thr["test 1%"]).mean() <= 0.01


def test_stress_run_prints_and_saves_matched_recall(tmp_path, monkeypatch, capsys):
    d = _stream(n=6000)
    test_neg = d.split.test & (d.y == 0)
    scores = np.zeros(len(d.y))
    scores[test_neg] = np.arange(test_neg.sum())
    scores[d.split.test & (d.y == 1)] = scores.max() - 1.5
    injected_id, native_id = np.unique(
        d.meta["attempt_id"][d.split.test & (d.y == 1) & (d.meta["attempt_id"] >= 0)]
    )[:2]
    frame = pl.DataFrame({"attempt_id": [int(native_id)], "timestamp": [0], "split": ["test"]})
    injected = [SimpleNamespace(attempt_id=int(injected_id), scenario="default")]
    monkeypatch.setattr(stress, "load_ibm_frame", lambda *args: frame)
    monkeypatch.setattr(stress, "inject", lambda *args, **kwargs: (frame, injected))
    monkeypatch.setattr(stress, "compute_graph_features", lambda *args: None)
    monkeypatch.setattr(stress, "prepare_ibm_frame", lambda *args, **kwargs: d)
    monkeypatch.setattr(stress, "pattern_stats", lambda *args: [])
    monkeypatch.setattr(stress, "fit_and_score", lambda *args: (scores, scores, 0.0))

    cfg = tmp_path / "stress.yaml"
    cfg.write_text(
        yaml.safe_dump(
            {
                "name": "stress",
                "data_root": "unused",
                "results_dir": str(tmp_path),
                "variant": "HI-Small",
                "features": "tabular+graph",
                "rings_per_pattern": 1,
                "scenarios": [{"name": "default"}],
                "models": [{"model": "xgb", "label": "XGB"}],
            }
        ),
        encoding="utf-8",
    )
    stress.run(cfg)

    printed = capsys.readouterr().out
    assert "recall_k2@test 1%" in printed
    assert "recall_k2@test 0.1%" in printed
    saved = json.loads((tmp_path / "stress.json").read_text(encoding="utf-8"))
    model = saved["models"]["XGB"]
    for group in ("by_scenario", "by_scenario_pattern"):
        assert {row["scenario"] for row in model[group]} == {"default", "native"}
        for row in model[group]:
            assert row["recall_k2@test 1%"] == 1.0
            assert row["recall_k2@test 0.1%"] == 0.0
