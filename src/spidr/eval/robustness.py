"""Feature 11 distribution-shift experiments: frozen models, thresholds fixed on validation.

    uv run --extra gnn python -m spidr.eval.robustness experiments/configs/x2_robustness.yaml
    uv run python -m spidr.eval.robustness --table   # the robustness table, as markdown

For every (model, seed) of the config, on IBM AML:

* **Full fit** on the training variant (HI-Small), all labels. Thresholds at 1% / 0.1% FPR
  and best F1 come from its validation scores and are then frozen.
  - *Decay*: the test period is cut into ``window_h`` windows. Per window: PR-AUC, and
    recall / FPR at the frozen thresholds.
  - *Prevalence shift*: the same model scores the shift variant (LI-Small, its own online
    features, identical columns). Reported on its test period: PR-AUC, recall, realised
    FPR, precision and alerts per day at the frozen HI thresholds, plus recall when the
    thresholds are refit on the shift variant's *validation* scores (a recalibration,
    no test data touched).
* **Held-out pattern P**: refit with P's laundering transfers removed from the train and
  val labels. They stay in the stream, so graph features and GNN neighbourhoods still see
  them; they just never enter a loss or a threshold. Reported: test recall of P
  transfers and ring recall of P attempts at the val thresholds, next to the full fit
  of the same seed.

Elliptic decay and the step-43 dark-market shutdown come from the per-step test F1 the
harness already records for every Elliptic run (``elliptic_shutdown``).

Results go to ``results/<name>.json``, rewritten after every run; an interrupted run
resumes and skips the (label, seed) pairs already there.
"""

from __future__ import annotations

import json
import sys
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import yaml

from spidr.data.prepare import Prepared, prepare_ibm
from spidr.data.splits import Split
from spidr.eval.metrics import (
    best_f1_threshold,
    fpr_at_threshold,
    pr_auc,
    recall_at_threshold,
    threshold_at_fpr,
)
from spidr.models.baselines import make_model
from spidr.synth.stress import ring_table

FPRS = {"1%": 0.01, "0.1%": 0.001}
SHUTDOWN_STEP = 43  # Elliptic: the dark market closes; test steps are 35-49


def fit_and_score(name: str, params: dict, seed: int, data: Prepared, others=()):
    """Train on ``data`` (its train/val masks), score it and every stream in ``others``."""
    model = make_model(name, seed, params)
    sp = data.split
    if getattr(model, "needs_graph", False):
        model.fit_graph(data)
        return model.predict_graph(data), [model.predict_graph(o) for o in others]
    model.fit(data.X[sp.train], data.y[sp.train], data.X[sp.val], data.y[sp.val])
    return model.predict(data.X), [model.predict(o.X) for o in others]


def val_thresholds(y_val: np.ndarray, s_val: np.ndarray) -> dict[str, float]:
    thr = {tag: threshold_at_fpr(y_val, s_val, f) for tag, f in FPRS.items()}
    thr["f1"] = best_f1_threshold(y_val, s_val)
    return thr


def hold_out(data: Prepared, pattern: str) -> Prepared:
    """Same stream and features; ``pattern``'s laundering transfers leave train and val."""
    p = (data.y == 1) & (data.meta["pattern"] == pattern)
    sp = data.split
    return replace(data, split=Split(sp.train & ~p, sp.val & ~p, sp.test))


def at_thresholds(y: np.ndarray, s: np.ndarray, thr: dict, days: float) -> dict:
    out: dict = {"pr_auc": pr_auc(y, s), "n": int(len(y)), "positives": int(y.sum())}
    for tag, t in thr.items():
        flag = s > t
        out[f"recall@{tag}"] = recall_at_threshold(y, s, t)
        out[f"fpr@{tag}"] = fpr_at_threshold(y, s, t)
        out[f"precision@{tag}"] = float(y[flag].mean()) if flag.any() else float("nan")
        out[f"alerts_per_day@{tag}"] = float(flag.sum() / days)
    return out


def decay(data: Prepared, s: np.ndarray, thr: dict, window_h: float) -> list[dict]:
    te = data.split.test
    ts, y, st = data.meta["ts"][te], data.y[te], s[te]
    t0, rows = ts.min(), []
    for k in range(int(np.ceil((ts.max() - t0 + 1) / (window_h * 3600)))):
        w = (ts >= t0 + k * window_h * 3600) & (ts < t0 + (k + 1) * window_h * 3600)
        if not w.any() or not y[w].any():
            continue
        span_d = (ts[w].max() - ts[w].min() + 60) / 86400
        rows.append(
            {"window": k, "start_h": k * window_h, **at_thresholds(y[w], st[w], thr, span_d)}
        )
    return rows


def _days(data: Prepared, mask: np.ndarray) -> float:
    ts = data.meta["ts"][mask]
    return float((ts.max() - ts.min() + 60) / 86400)


def shift(src: Prepared, s_src: np.ndarray, dst: Prepared, s_dst: np.ndarray, thr: dict) -> dict:
    te = dst.split.test
    out = {
        "source_test": at_thresholds(
            src.y[src.split.test], s_src[src.split.test], thr, _days(src, src.split.test)
        ),
        "target_test": at_thresholds(dst.y[te], s_dst[te], thr, _days(dst, te)),
    }
    refit = val_thresholds(dst.y[dst.split.val], s_dst[dst.split.val])
    out["target_test_target_val_thresholds"] = at_thresholds(
        dst.y[te], s_dst[te], refit, _days(dst, te)
    )
    return out


def pattern_recall(data: Prepared, s: np.ndarray, thr: dict, pattern: str) -> dict:
    """Transfer and ring (k=1, k=2) recall of ``pattern`` in the test period."""
    te = data.split.test
    p = te & (data.y == 1) & (data.meta["pattern"] == pattern)
    out: dict = {"transfers": int(p.sum())}
    rings = ring_table(data, s, {k: v for k, v in thr.items() if k in FPRS})
    rings = rings.filter(rings["pattern"] == pattern)
    out["rings"] = rings.height
    for tag in FPRS:
        out[f"transfer_recall@{tag}"] = float((s[p] > thr[tag]).mean())
        out[f"ring_recall_k1@{tag}"] = float(rings[f"det_k1@{tag}"].mean())
        out[f"ring_recall_k2@{tag}"] = float(rings[f"det_k2@{tag}"].mean())
    return out


def run_one(cfg: dict, spec: dict, seed: int, data: Prepared, target: Prepared) -> dict:
    name, params = spec["model"], spec.get("params", {})
    t0 = time.perf_counter()
    s, (s_tgt,) = fit_and_score(name, params, seed, data, [target])
    thr = val_thresholds(data.y[data.split.val], s[data.split.val])
    row: dict = {
        "label": spec["label"],
        "rung": spec.get("rung"),
        "model": name,
        "features": spec["features"],
        "seed": seed,
        "thresholds": thr,
        "decay": decay(data, s, thr, cfg.get("window_h", 12)),
        "shift": shift(data, s, target, s_tgt, thr),
        "holdout": {},
    }
    for pat in cfg.get("holdout_patterns", []):
        ho = hold_out(data, pat)
        s_ho, _ = fit_and_score(name, params, seed, ho)
        thr_ho = val_thresholds(ho.y[ho.split.val], s_ho[ho.split.val])
        te = data.split.test
        row["holdout"][pat] = {
            "seen": pattern_recall(data, s, thr, pat),
            "held_out": pattern_recall(data, s_ho, thr_ho, pat),
            "held_out_test_pr_auc": pr_auc(data.y[te], s_ho[te]),
        }
    row["seconds"] = round(time.perf_counter() - t0, 1)
    return row


def elliptic_shutdown(results_dir: str | Path = "results") -> list[dict]:
    """Mean test F1 per step before (35-42) and after (43-49) the shutdown, per Elliptic run."""
    by_label: dict[str, list[dict]] = {}
    for p in sorted(Path(results_dir).glob("*elliptic*.jsonl")):
        for line in p.read_text().splitlines():
            r = json.loads(line)
            if "test_f1_by_step" in r:
                by_label.setdefault(r["label"], []).append(r["test_f1_by_step"])
    out = []
    for label, runs in by_label.items():
        pre = [np.mean([v for k, v in f.items() if int(k) < SHUTDOWN_STEP]) for f in runs]
        post = [np.mean([v for k, v in f.items() if int(k) >= SHUTDOWN_STEP]) for f in runs]
        out.append(
            {
                "label": label,
                "seeds": len(runs),
                "f1_steps_35_42": float(np.mean(pre)),
                "f1_steps_35_42_std": float(np.std(pre)),
                "f1_steps_43_49": float(np.mean(post)),
                "f1_steps_43_49_std": float(np.std(post)),
            }
        )
    return out


RUNGS = {  # (model, features without '-format') -> ladder rung
    ("lr", "tabular+graph"): "Floor",
    ("xgb", "tabular"): "R0",
    ("xgb", "tabular+graph"): "R1",
    ("edge_gnn", "tabular+graph"): "R2",
    ("tgn", "tabular+graph"): "R3",
}
STRESS_RUNGS = {"XGB": "R1", "TGN": "R3"}  # stress-test model label prefix -> rung


def _ms(vals: list[float], digits: int = 3) -> str:
    vals = [v for v in vals if v is not None and np.isfinite(v)]
    if not vals:
        return "—"
    if len(vals) == 1:
        return f"{vals[0]:.{digits}f}"
    return f"{np.mean(vals):.{digits}f} ± {np.std(vals):.{digits}f}"


def robustness_table(results_dir: str | Path = "results", name: str = "x2_robustness") -> str:
    """One markdown table, ladder rungs x experiments, from x1/x2/s1/s2 result files."""
    rd = Path(results_dir)
    cells: dict[str, dict[str, str]] = {r: {} for r in RUNGS.values()}
    x2 = rd / f"{name}.json"
    if x2.exists():
        runs = json.loads(x2.read_text())["runs"]
        cells |= {r["rung"]: {} for r in runs if r.get("rung") and r["rung"] not in cells}
        for rung in cells:
            rs = [r for r in runs if r.get("rung") == rung]
            if not rs:
                continue
            c = cells[rung]
            c["seeds"] = str(len(rs))
            c["HI test PR-AUC"] = _ms([r["shift"]["source_test"]["pr_auc"] for r in rs])
            c["R@1% first → last 12h"] = (
                _ms([r["decay"][0]["recall@1%"] for r in rs], 2)
                + " → "
                + _ms([r["decay"][-1]["recall@1%"] for r in rs], 2)
            )
            c["LI PR-AUC"] = _ms([r["shift"]["target_test"]["pr_auc"] for r in rs])
            c["LI FPR @ HI 1% thr"] = _ms([r["shift"]["target_test"]["fpr@1%"] for r in rs], 4)
            c["LI precision @ HI 1% thr (HI)"] = (
                _ms([r["shift"]["target_test"]["precision@1%"] for r in rs])
                + f" ({_ms([r['shift']['source_test']['precision@1%'] for r in rs])})"
            )
            for pat in rs[0]["holdout"]:
                c[f"{pat} R@1% seen → held out"] = (
                    _ms([r["holdout"][pat]["seen"]["transfer_recall@1%"] for r in rs], 2)
                    + " → "
                    + _ms([r["holdout"][pat]["held_out"]["transfer_recall@1%"] for r in rs], 2)
                )
    x1 = rd / "x1_format_blind.jsonl"
    if x1.exists():
        rows = [json.loads(line) for line in x1.read_text().splitlines() if line.strip()]
        for (model, feats), rung in RUNGS.items():
            rs = [r for r in rows if r["model"] == model and r["features"] == f"{feats}-format"]
            if rs:
                cells[rung]["format-blind PR-AUC"] = _ms([r["test_pr_auc"] for r in rs])
    for filename, label_prefix in (
        ("s1_stress", "rings"),
        ("s2_stress_format_blind", "blind rings"),
    ):
        p = rd / f"{filename}.json"
        if not p.exists():
            continue
        for label, m in json.loads(p.read_text())["models"].items():
            rung = STRESS_RUNGS.get(label.split(" ")[0])
            key = "recall_k2@test 0.1%"
            threshold = "0.1% test FPR"
            if key not in m["by_scenario"][0]:
                key = "recall_k2@0.1%"
                threshold = "val 0.1% threshold"
            sc = {s["scenario"]: s[key] for s in m["by_scenario"]}
            if rung:
                cells[rung][f"{label_prefix} k2 ({threshold}) ACH / mix / native"] = (
                    f"{sc['default']:.2f} / {sc['format_mix']:.2f} / {sc['native']:.2f}"
                )
    cols = list(dict.fromkeys(k for c in cells.values() for k in c))
    lines = ["| Rung | " + " | ".join(cols) + " |", "|---|" + "---|" * len(cols)]
    for rung, c in cells.items():
        lines.append(f"| {rung} | " + " | ".join(c.get(k, "—") for k in cols) + " |")
    out = ["**IBM AML HI-Small** (test split, frozen models)", "", *lines]
    if x2.exists():
        sd = json.loads(x2.read_text()).get("elliptic_shutdown", [])
        out += [
            "",
            "**Elliptic dark-market shutdown** (mean per-step test F1, val threshold)",
            "",
            "| Model | Seeds | Steps 35–42 | Steps 43–49 |",
            "|---|---|---|---|",
        ]
        for r in sd:
            out.append(
                f"| {r['label']} | {r['seeds']} | {r['f1_steps_35_42']:.3f} ± "
                f"{r['f1_steps_35_42_std']:.3f} | {r['f1_steps_43_49']:.3f} ± "
                f"{r['f1_steps_43_49_std']:.3f} |"
            )
    return "\n".join(out)


def run(path: str | Path, results_dir: str | Path = "results") -> dict:
    cfg = yaml.safe_load(Path(path).read_text())
    out_path = Path(results_dir) / f"{cfg['name']}.json"
    result = json.loads(out_path.read_text()) if out_path.exists() else {"runs": []}
    result["config"] = cfg
    done = {(r["label"], r["seed"]) for r in result["runs"]}
    cache: dict[tuple[str, str], Prepared] = {}

    def get(variant: str, feats: str) -> Prepared:
        if (variant, feats) not in cache:
            cache[(variant, feats)] = prepare_ibm(cfg["data_root"], variant, feats)
        return cache[(variant, feats)]

    for spec in cfg["models"]:
        for seed in spec.get("seeds", cfg.get("seeds", [0])):
            if (spec["label"], seed) in done:
                continue
            data = get(cfg["variant"], spec["features"])
            target = get(cfg["shift_variant"], spec["features"])
            if target.feature_names != data.feature_names:
                raise ValueError("shift variant has a different feature layout")
            row = run_one(cfg, spec, seed, data, target)
            result["runs"].append(row)
            result["elliptic_shutdown"] = elliptic_shutdown(results_dir)
            out_path.write_text(json.dumps(result, indent=1, default=float))
            sh, ho = row["shift"], row["holdout"]
            print(
                f"{row['label']:<30} seed={seed} "
                f"test pr_auc {sh['source_test']['pr_auc']:.3f} -> "
                f"{cfg['shift_variant']} {sh['target_test']['pr_auc']:.3f} "
                f"(fpr@1% {sh['target_test']['fpr@1%']:.4f}) | "
                + " ".join(
                    f"{p}: {v['seen']['transfer_recall@1%']:.2f}->"
                    f"{v['held_out']['transfer_recall@1%']:.2f}"
                    for p, v in ho.items()
                )
                + f" ({row['seconds']}s)",
                flush=True,
            )
    result["elliptic_shutdown"] = elliptic_shutdown(results_dir)
    out_path.write_text(json.dumps(result, indent=1, default=float))
    return result


if __name__ == "__main__":
    if sys.argv[1:] == ["--table"]:
        sys.stdout.reconfigure(encoding="utf-8")
        print(robustness_table())
    for p in (a for a in sys.argv[1:] if a != "--table"):
        run(p)
