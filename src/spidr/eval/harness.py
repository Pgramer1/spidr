"""Run an experiment config: every (model, feature set) x seed, train -> val -> test.

    uv run python -m spidr.eval.harness experiments/configs/r0_elliptic.yaml

Each config rewrites results/<name>.jsonl (one JSON line per run), so the results
always reflect the current code and config.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import yaml

from spidr.data.prepare import Prepared, prepare
from spidr.eval.cost import CostModel, cost_summary
from spidr.eval.metrics import (
    best_f1_threshold,
    minority_f1,
    ring_recall,
    summarize,
    threshold_at_fpr,
)
from spidr.models.baselines import make_model


def evaluate_run(data: Prepared, model_name: str, params: dict, seed: int) -> dict:
    sp = data.split
    model = make_model(model_name, seed, params)
    t0 = time.perf_counter()
    if getattr(model, "needs_graph", False):
        model.fit_graph(data)
        fit_s = time.perf_counter() - t0
        s_all = model.predict_graph(data)
        s_val, s_test = s_all[sp.val], s_all[sp.test]
    else:
        model.fit(data.X[sp.train], data.y[sp.train], data.X[sp.val], data.y[sp.val])
        fit_s = time.perf_counter() - t0
        s_val, s_test = model.predict(data.X[sp.val]), model.predict(data.X[sp.test])
    y_val, y_test = data.y[sp.val], data.y[sp.test]

    row: dict = {
        "seed": seed,
        "fit_seconds": round(fit_s, 2),
        **sp.sizes(),
        "test_prevalence": float(y_test.mean()),
        **summarize(y_val, s_val, y_test, s_test),
    }
    if hasattr(model, "best_iteration"):
        row["best_iteration"] = model.best_iteration
    if hasattr(model, "best_epoch"):
        row["best_epoch"] = model.best_epoch
    if getattr(model, "log", None):
        row["train_log"] = model.log
    if hasattr(model, "us_per_edge"):
        row["inference_us_per_edge"] = round(model.us_per_edge, 2)
    if "pattern" in data.meta:
        row.update(pattern_breakdown(data, s_val, s_test))
    if getattr(model, "booster", None) is not None:  # top features by total gain
        gain = model.booster.get_score(importance_type="total_gain")
        top = sorted(gain.items(), key=lambda kv: -kv[1])[:15]
        total = sum(gain.values()) or 1.0
        row["top_features"] = {data.feature_names[int(k[1:])]: round(v / total, 4) for k, v in top}
    if "amount_usd" in data.meta:
        a = data.meta["amount_usd"]
        cap = float(np.quantile(a[sp.train][data.y[sp.train] == 1], 0.9))
        row.update(
            cost_summary(
                y_val, s_val, a[sp.val], y_test, s_test, a[sp.test], CostModel(loss_cap_usd=cap)
            )
        )
    if "time_step" in data.meta:  # per-step F1 at the validation-chosen threshold
        t = best_f1_threshold(y_val, s_val)
        steps = data.meta["time_step"][sp.test]
        row["test_f1_by_step"] = {
            int(k): minority_f1(y_test[steps == k], s_test[steps == k], t) for k in np.unique(steps)
        }
    return row


def pattern_breakdown(data: Prepared, s_val: np.ndarray, s_test: np.ndarray) -> dict:
    """Test recall of laundering transfers and rings, by pattern, at the val 1%-FPR threshold.

    Transfers that are laundering but belong to no listed attempt count as 'UNLISTED'.
    """
    sp = data.split
    thr = threshold_at_fpr(data.y[sp.val], s_val, 0.01)
    flagged = s_test > thr
    y = data.y[sp.test]
    pat = data.meta["pattern"][sp.test]
    pat = np.where((y == 1) & (pat == ""), "UNLISTED", pat)
    by_pattern = {
        str(p): float(flagged[(y == 1) & (pat == p)].mean()) for p in np.unique(pat[y == 1])
    }
    att = data.meta["attempt_id"][sp.test]
    ids = [int(a) if a >= 0 else None for a in att]
    pattern_of = {int(a): str(p) for a, p in zip(att, pat, strict=True) if a >= 0}
    return {
        "test_recall_by_pattern@fpr0.01": by_pattern,
        "test_ring_recall@fpr0.01": ring_recall(ids, flagged, pattern_of),
    }


def run_config(path: str | Path, results_dir: str | Path = "results") -> list[dict]:
    cfg = yaml.safe_load(Path(path).read_text())
    out_path = Path(results_dir) / f"{cfg['name']}.jsonl"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    cache: dict[str, Prepared] = {}
    with out_path.open("w") as f:
        for spec in cfg["runs"]:
            feats = spec["features"]
            if feats not in cache:
                cache[feats] = prepare(
                    cfg["dataset"], feats, cfg["data_root"], cfg.get("variant", "HI-Small")
                )
            for seed in spec.get("seeds", cfg.get("seeds", [0])):
                row = {
                    "experiment": cfg["name"],
                    "dataset": cfg["dataset"],
                    "variant": cfg.get("variant"),
                    "model": spec["model"],
                    "label": spec.get("label", f"{spec['model']}:{feats}"),
                    "features": feats,
                    **evaluate_run(cache[feats], spec["model"], spec.get("params", {}), seed),
                }
                f.write(json.dumps(row) + "\n")
                f.flush()
                rows.append(row)
                print(
                    f"{row['label']:<28} seed={seed} pr_auc={row['test_pr_auc']:.4f} "
                    f"r@1%={row['test_recall@fpr0.01']:.4f} f1={row['test_f1']:.4f} "
                    f"({row['fit_seconds']}s)",
                    flush=True,
                )
    return rows


if __name__ == "__main__":
    for p in sys.argv[1:]:
        run_config(p)
