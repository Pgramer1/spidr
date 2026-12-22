"""Aggregate results/*.jsonl into mean ± std tables.

    uv run python -m spidr.eval.report

Writes results/summary.json (for the dashboard) and rewrites the README block
between <!-- results:start --> and <!-- results:end -->.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

import numpy as np

METRICS = [
    ("test_pr_auc", "PR-AUC"),
    ("test_roc_recall@fpr0.01", "R@1%FPR"),
    ("test_roc_recall@fpr0.001", "R@0.1%FPR"),
    ("test_recall@fpr0.01", "R, val 1% thr"),
    ("test_realised_fpr@0.01", "its test FPR"),
    ("test_f1", "F1"),
    ("test_cost_usd", "Cost (USD)"),
    ("test_cost_flag_none_usd", "Cost, no alerts"),
]
DATASET_NAMES = {"elliptic": "Elliptic", "ibm_aml": "IBM AML"}


def load_rows(results_dir: str | Path = "results") -> list[dict]:
    rows = []
    for p in sorted(Path(results_dir).glob("*.jsonl")):
        rows += [
            json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()
        ]
    return rows


def aggregate(rows: list[dict]) -> list[dict]:
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        groups[(r["dataset"], r.get("variant"), r["experiment"], r["label"])].append(r)
    out = []
    for (dataset, variant, experiment, label), rs in groups.items():
        agg = {
            "dataset": dataset,
            "variant": variant,
            "experiment": experiment,
            "label": label,
            "n_seeds": len(rs),
        }
        for key, _ in METRICS:
            vals = [r[key] for r in rs if r.get(key) is not None]
            if vals:
                agg[key] = {"mean": float(np.mean(vals)), "std": float(np.std(vals))}
        out.append(agg)
    return out


def _fmt(v: dict | None, key: str) -> str:
    if v is None:
        return "—"
    if key == "test_cost_usd":
        return f"{v['mean'] / 1e6:,.2f}M ± {v['std'] / 1e6:,.2f}M"
    if key == "test_cost_flag_none_usd":
        return f"{v['mean'] / 1e6:,.2f}M"
    if "realised_fpr" in key:
        return f"{100 * v['mean']:.1f}%"
    return f"{v['mean']:.3f} ± {v['std']:.3f}"


def to_markdown(aggs: list[dict]) -> str:
    parts = []
    for dataset, variant in sorted({(a["dataset"], a.get("variant") or "") for a in aggs}):
        rows = [a for a in aggs if a["dataset"] == dataset and (a.get("variant") or "") == variant]
        cols = [(k, n) for k, n in METRICS if any(k in a for a in rows)]
        title = DATASET_NAMES.get(dataset, dataset) + (f" ({variant})" if variant else "")
        lines = [
            f"**{title}**, test split (mean ± std over seeds)",
            "",
            "| Model | Seeds | " + " | ".join(n for _, n in cols) + " |",
            "|---|---|" + "---|" * len(cols),
        ]
        for a in rows:
            lines.append(
                f"| {a['label']} | {a['n_seeds']} | "
                + " | ".join(_fmt(a.get(k), k) for k, _ in cols)
                + " |"
            )
        parts.append("\n".join(lines))
    parts.append(
        "R@x%FPR: recall where the *test* ROC curve is at x% FPR, so every model is compared "
        "at the same false-positive rate (— = run predates this metric). R, val 1% thr: "
        "recall at the deployable threshold fit on validation for 1% FPR; its test FPR is "
        "what that threshold actually flags on test, which drifts differently per model."
    )
    return "\n\n".join(parts)


def update_readme(markdown: str, readme: str | Path = "README.md") -> None:
    p = Path(readme)
    text = p.read_text(encoding="utf-8")
    block = f"<!-- results:start -->\n{markdown}\n<!-- results:end -->"
    new, n = re.subn(
        r"<!-- results:start -->.*?<!-- results:end -->", lambda _: block, text, flags=re.S
    )
    if n != 1:
        raise ValueError("README needs exactly one results:start/end block")
    p.write_text(new, encoding="utf-8")


def benchmark_markdown(results_dir: Path) -> str:
    parts: list[str] = []
    latency = results_dir / "bench_latency.json"
    if latency.exists():
        by_mode: dict[tuple[int, bool, int], list[dict]] = defaultdict(list)
        for sweep in json.loads(latency.read_text(encoding="utf-8")):
            key = (sweep["batch_max"], sweep.get("tier2", False), int(sweep["seconds_per_step"]))
            by_mode[key].extend(sweep["steps"])
        lines = [
            "### Streaming latency",
            "",
            "| Max batch | Ring detector | Step | Fastest passing rate (/s) | p50 | p95 | p99 |",
            "|---:|---|---:|---:|---:|---:|---:|",
        ]
        for (size, tier2, seconds), steps in sorted(by_mode.items()):
            passing = [s for s in steps if s["scored"] == s["sent"] and s["p95_ms"] < 100]
            if passing:
                row = max(passing, key=lambda s: s["achieved_rate"])
                lines.append(
                    f"| {size} | {'running' if tier2 else 'off'} | {seconds} s | "
                    f"{row['achieved_rate']:,.1f} | {row['p50_ms']:.1f} ms | "
                    f"{row['p95_ms']:.1f} ms | {row['p99_ms']:.1f} ms |"
                )
        parts.append("\n".join(lines))
        parts.append(
            "The processor snapshots its state every 120 s, which briefly delays scoring. "
            "Only the steps longer than that are sure to include one."
        )

    memory = results_dir / "stream_memory.json"
    if memory.exists():
        row = json.loads(memory.read_text(encoding="utf-8"))
        parts.append(
            f"After the seed-2 replay, the processor container used "
            f"{row['processor_memory'].split(' / ')[0]} with {row['graph_edges']:,} live edges. "
            f"The serialized snapshot occupied {row['snapshot_bytes'] / 2**20:.1f} MiB."
        )

    api = results_dir / "bench_score.json"
    if api.exists():
        official = [
            r for r in json.loads(api.read_text(encoding="utf-8")) if r["label"] == "official"
        ]
        if official:
            row = official[-1]
            parts.append(
                f"Read-only score API inside Compose, {row['n']:,} warm requests. "
                f"p95 round trip {row['client_ms']['p95']:.2f} ms, "
                f"p95 server time {row['server_ms']['p95']:.2f} ms."
            )

    rings = results_dir / "ring_eval.json"
    if rings.exists():
        row = json.loads(rings.read_text(encoding="utf-8"))[-1]
        lines = [
            "### Live ring replay",
            "",
            "| Scenario | Attempts | Recall | Median time to detection (stream hours) |",
            "|---|---:|---:|---:|",
        ]
        for name, metric in row["recall"].items():
            delay = metric["median_ttd_h"]
            delay_text = "—" if delay is None else f"{delay:.2f}"
            lines.append(
                f"| {name} | {metric['attempts']} | {metric['recall']:.1%} | {delay_text} |"
            )
        parts.append("\n".join(lines))

    stress = results_dir / "s1_stress.json"
    if stress.exists():
        models = json.loads(stress.read_text(encoding="utf-8"))["models"]
        model_rows = [
            {
                row["pattern"]: row
                for row in m["by_scenario_pattern"]
                if row["scenario"] == "default"
            }
            for m in models.values()
        ]
        key = "recall_k2@test 0.1%"
        patterns = sorted({p for rows in model_rows for p in rows})
        if patterns and all(key in row for rows in model_rows for row in rows.values()):
            lines = [
                "### Injected ring recall by pattern",
                "",
                "Default scenario, k=2 at matched 0.1% test FPR (seed 0).",
                "",
                "| Pattern | " + " | ".join(models) + " |",
                "|---|" + "---:|" * len(models),
            ]
            for pattern in patterns:
                values = [
                    f"{rows[pattern][key]:.1%}" if pattern in rows else "—" for rows in model_rows
                ]
                lines.append(f"| {pattern} | " + " | ".join(values) + " |")
            parts.append("\n".join(lines))
    return "\n\n".join(parts)


def main(results_dir: str = "results", readme: str = "README.md") -> str:
    aggs = aggregate(load_rows(results_dir))
    Path(results_dir, "summary.json").write_text(json.dumps(aggs, indent=2), encoding="utf-8")
    md = to_markdown(aggs)
    if Path(results_dir, "x2_robustness.json").exists():
        from spidr.eval.robustness import robustness_table

        md += f"\n\n### Offline robustness\n\n{robustness_table(results_dir)}"
    benchmarks = benchmark_markdown(Path(results_dir))
    if benchmarks:
        md += f"\n\n{benchmarks}"
    update_readme(md, readme)
    return md


if __name__ == "__main__":
    print(main())
