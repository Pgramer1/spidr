"""Figures for the README and write-up.

uv run python -m spidr.eval.plots
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402


def elliptic_per_step(
    results_dir: str | Path = "results", out: str | Path = "results/elliptic_per_step.png"
) -> Path | None:
    """Mean illicit F1 per test time step for each reported Elliptic model."""
    series: dict[str, dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))
    for p in Path(results_dir).glob("*.jsonl"):
        for line in p.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            if r.get("dataset") != "elliptic" or "test_f1_by_step" not in r:
                continue
            for step, f1 in r["test_f1_by_step"].items():
                series[r["label"]][int(step)].append(f1)
    if not series:
        return None
    fig, ax = plt.subplots(figsize=(8, 3.6), dpi=150)
    for label, by_step in sorted(series.items()):
        steps = sorted(by_step)
        ax.plot(steps, [np.mean(by_step[s]) for s in steps], marker="o", ms=3, lw=1.5, label=label)
    ax.axvline(42.5, color="0.4", ls="--", lw=1)
    ax.text(42.7, 0.95, "dark market\nshutdown", fontsize=8, color="0.3", va="top")
    ax.set(
        xlabel="Test time step",
        ylabel="Illicit F1",
        ylim=(0, 1),
        title="Elliptic: per-step illicit F1 (threshold fit on validation)",
    )
    ax.grid(alpha=0.3)
    ax.legend(fontsize=7, loc="lower left")
    fig.tight_layout()
    out = Path(out)
    fig.savefig(out)
    plt.close(fig)
    return out


def stress_sweeps(
    path: str | Path = "results/s1_stress.json", out: str | Path = "results/stress_sweeps.png"
) -> Path | None:
    """Ring recall (>= 2 transfers flagged at 0.1% FPR) per stress scenario and model."""
    path = Path(path)
    if not path.exists():
        return None
    res = json.loads(path.read_text(encoding="utf-8"))
    models = list(res["models"])
    order = [s["name"] for s in res["config"]["scenarios"]] + ["native"]
    fig, ax = plt.subplots(figsize=(9, 3.6), dpi=150)
    width = 0.8 / len(models)
    x = np.arange(len(order))
    matched = all(
        "recall_k2@test 0.1%" in row
        for model in res["models"].values()
        for row in model["by_scenario"]
    )
    key = "recall_k2@test 0.1%" if matched else "recall_k2@0.1%"
    threshold = "0.1% matched test FPR" if matched else "validation 0.1% FPR threshold"
    for i, label in enumerate(models):
        rows = {r["scenario"]: r for r in res["models"][label]["by_scenario"]}
        vals = [rows[s][key] if s in rows else np.nan for s in order]
        ax.bar(x + (i - (len(models) - 1) / 2) * width, vals, width, label=label)
    ax.set_xticks(x, order, rotation=30, ha="right", fontsize=8)
    ax.set(
        ylabel="Ring recall",
        ylim=(0, 1),
        title=f"Ring recall (k=2, {threshold})",
    )
    ax.grid(axis="y", alpha=0.3)
    ax.legend(fontsize=7, loc="lower left")
    fig.tight_layout()
    out = Path(out)
    fig.savefig(out)
    plt.close(fig)
    return out


def streaming_latency(
    path: str | Path = "results/bench_latency.json", out: str | Path = "results/stream_latency.png"
) -> Path | None:
    path = Path(path)
    if not path.exists():
        return None
    series: dict[tuple[int, bool], dict[float, dict]] = defaultdict(dict)
    for sweep in json.loads(path.read_text(encoding="utf-8")):
        if sweep["seconds_per_step"] != 30:  # longer runs include a snapshot; see the README table
            continue
        for step in sweep["steps"]:
            series[sweep["batch_max"], sweep.get("tier2", False)][step["target_rate"]] = step
    fig, ax = plt.subplots(figsize=(8, 4.2), dpi=150)
    for (size, tier2), steps in sorted(series.items()):
        ordered = [steps[rate] for rate in sorted(steps)]
        ax.plot(
            [step["achieved_rate"] for step in ordered],
            [step["p95_ms"] for step in ordered],
            marker="o",
            label=f"Max batch {size}" + (" + ring detector" if tier2 else ""),
        )
    ax.axhline(100, color="0.35", ls="--", lw=1, label="100 ms target")
    ax.set(
        xlabel="Achieved transfers per second",
        ylabel="Host-to-host latency, p95 (ms)",
        xscale="log",
        yscale="log",
    )
    ax.grid(alpha=0.3)
    ax.legend()
    fig.tight_layout()
    out = Path(out)
    fig.savefig(out)
    plt.close(fig)
    return out


if __name__ == "__main__":
    print(elliptic_per_step())
    print(stress_sweeps())
    print(streaming_latency())
