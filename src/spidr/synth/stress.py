"""Ring-level stress tests: inject rings into the IBM AML test period and measure detection.

    uv run python -m spidr.synth.stress experiments/configs/s1_stress.yaml

Models are trained once on the original stream (out-of-time, as everywhere else). Alert
thresholds are fixed on the original validation scores at 1% and 0.1% FPR; their realised
FPR on the original test negatives is recorded, and the "test 1%" / "test 0.1%" columns
repeat the ring metrics at thresholds that flag exactly that share of the original test
negatives (matched FPR, for comparing models; not deployable). The injected
stream is then replayed through the same online feature engine and scored. Injection only
touches the test period, so validation scores are unchanged (checked).

Per ring: detected if >= k of its transfers are flagged (k = 1, or k = 2 capped at the
ring size), and time-to-detection
= first flagged transfer - first ring transfer, in stream hours. The same metrics are
computed for native IBM AML attempts that start in the test period.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import polars as pl
import yaml

from spidr.data.prepare import (
    Prepared,
    compute_graph_features,
    load_ibm_frame,
    parse_feature_spec,
    prepare_ibm_frame,
)
from spidr.eval.metrics import threshold_at_fpr
from spidr.models.baselines import make_model
from spidr.synth.injector import PATTERNS, RingSpec, inject, native_templates

FPRS = {"1%": 0.01, "0.1%": 0.001}
KNOBS = ("n_transfers", "duration_h", "payment_format", "camouflage", "structuring")


def fit_and_score(name: str, params: dict, seed: int, orig: Prepared, inj: Prepared):
    model = make_model(name, seed, params)
    sp = orig.split
    if getattr(model, "needs_graph", False):
        model.fit_graph(orig)
        s_orig = model.predict_graph(orig)
        s_inj = model.predict_graph(inj)
        # GPU scatter sums are non-deterministic; measure how much a replay of the
        # *same* stream moves the scores, to separate that from any leakage
        model.replay_noise = float(np.abs(model.predict_graph(orig) - s_orig).max())
    else:
        model.fit(orig.X[sp.train], orig.y[sp.train], orig.X[sp.val], orig.y[sp.val])
        s_orig, s_inj = model.predict(orig.X), model.predict(inj.X)
    return s_orig, s_inj, getattr(model, "replay_noise", 0.0)


def ring_table(data: Prepared, scores: np.ndarray, thresholds: dict, ids: set | None = None):
    """One row per ring (attempt) whose transfers are scored, restricted to the test split."""
    m = data.meta
    test = data.split.test & (data.y == 1) & (m["attempt_id"] >= 0)
    df = pl.DataFrame(
        {
            "attempt_id": m["attempt_id"][test],
            "pattern": m["pattern"][test],
            "ts": m["ts"][test],
            "score": scores[test],
        }
    )
    if ids is not None:
        df = df.filter(pl.col("attempt_id").is_in(list(ids)))
    aggs = [pl.len().alias("n"), pl.col("ts").min().alias("start"), pl.col("ts").max().alias("end")]
    for tag, thr in thresholds.items():
        hit = pl.col("score") > thr
        aggs += [
            hit.sum().alias(f"flagged@{tag}"),
            pl.col("ts").filter(hit).min().alias(f"first_flag@{tag}"),
        ]
    out = df.group_by("attempt_id", "pattern").agg(aggs)
    cols = []
    for tag in thresholds:
        cols += [
            (pl.col(f"flagged@{tag}") >= 1).alias(f"det_k1@{tag}"),
            (pl.col(f"flagged@{tag}") >= pl.min_horizontal(2, pl.col("n"))).alias(f"det_k2@{tag}"),
            ((pl.col(f"first_flag@{tag}") - pl.col("start")) / 3600).alias(f"ttd_h@{tag}"),
            (pl.col(f"first_flag@{tag}") < pl.col("end"))
            .fill_null(False)
            .alias(f"before_end@{tag}"),
        ]
    return out.with_columns(cols, duration_h=(pl.col("end") - pl.col("start")) / 3600)


def summarise(t: pl.DataFrame, by: list[str], tags=tuple(FPRS)) -> pl.DataFrame:
    aggs = [pl.len().alias("rings")]
    for tag in tags:
        aggs += [
            pl.col(f"det_k1@{tag}").mean().alias(f"recall_k1@{tag}"),
            pl.col(f"det_k2@{tag}").mean().alias(f"recall_k2@{tag}"),
            pl.col(f"before_end@{tag}").mean().alias(f"caught_before_end@{tag}"),
            pl.col(f"ttd_h@{tag}").median().alias(f"median_ttd_h@{tag}"),
        ]
    return t.group_by(by).agg(aggs).sort(by)


def pattern_stats(df: pl.DataFrame, rings: list, scenario: str = "default") -> list[dict]:
    """Injected (default scenario) vs native train-period attempts: size and duration."""
    nat = native_templates(df)
    out = []
    for p in PATTERNS:
        n = nat.filter(pl.col("pattern") == p)
        r = [x for x in rings if x.pattern == p and x.scenario == scenario]
        dur = [(x.formation_end - x.formation_start).total_seconds() / 3600 for x in r]
        out.append(
            {
                "pattern": p,
                "native_n_median": float(n["n"].median()),
                "injected_n_median": float(np.median([x.n_transfers for x in r])),
                "native_duration_h_median": float(n["duration_h"].median()),
                "injected_duration_h_median": float(np.median(dur)),
                "native_rings": n.height,
                "injected_rings": len(r),
            }
        )
    return out


def run(path: str | Path) -> dict:
    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    seed, feats = cfg.get("seed", 0), cfg["features"]
    df = load_ibm_frame(cfg["data_root"], cfg["variant"])
    orig = prepare_ibm_frame(df, feats, variant=cfg["variant"])

    specs = []
    for sc in cfg["scenarios"]:
        knobs = {k: sc[k] for k in KNOBS if k in sc}
        specs += [
            RingSpec(p, count=cfg["rings_per_pattern"], scenario=sc["name"], **knobs)
            for p in PATTERNS
        ]
    inj_df, rings = inject(df, specs, seed=seed)
    print(f"injected {len(rings)} rings, {inj_df.height - df.height:,} transfers", flush=True)
    t0 = time.perf_counter()
    graph = compute_graph_features(inj_df, parse_feature_spec(feats)[1])
    print(f"replayed injected stream in {time.perf_counter() - t0:.0f}s", flush=True)
    inj = prepare_ibm_frame(inj_df, feats, graph=graph)
    scenario_of = {r.attempt_id: r.scenario for r in rings}
    injected_ids = set(scenario_of)
    native_start = (
        df.filter(pl.col("attempt_id").is_not_null())
        .group_by("attempt_id")
        .agg(pl.col("split").sort_by("timestamp").first())
        .filter(pl.col("split") == "test")["attempt_id"]
    )

    result: dict = {"config": cfg, "pattern_stats": pattern_stats(df, rings), "models": {}}
    for mdl in cfg["models"]:
        t0 = time.perf_counter()
        s_orig, s_inj, noise = fit_and_score(mdl["model"], mdl.get("params", {}), seed, orig, inj)
        thr = {
            tag: threshold_at_fpr(orig.y[orig.split.val], s_orig[orig.split.val], f)
            for tag, f in FPRS.items()
        }
        # Val thresholds can land far from their nominal FPR on test, differently per
        # model. "test X%" thresholds flag exactly X% of the original test negatives, so
        # ring recall can be compared across models at the same realised FPR.
        te, neg = orig.split.test, orig.split.test & (orig.y == 0)
        realised = {tag: float((s_orig[neg] > t).mean()) for tag, t in thr.items()}
        thr |= {
            f"test {tag}": threshold_at_fpr(orig.y[te], s_orig[te], f) for tag, f in FPRS.items()
        }
        tags = tuple(thr)
        val_shift = float(np.abs(s_orig[orig.split.val] - s_inj[inj.split.val]).max())
        t_inj = ring_table(inj, s_inj, thr, injected_ids).with_columns(
            scenario=pl.col("attempt_id").replace_strict(scenario_of, return_dtype=pl.Utf8)
        )
        t_nat = ring_table(orig, s_orig, thr, set(native_start)).with_columns(
            scenario=pl.lit("native")
        )
        both = pl.concat([t_inj, t_nat], how="diagonal")
        by_scenario = summarise(both, ["scenario"], tags)
        result["models"][mdl["label"]] = {
            "thresholds": thr,
            "realised_test_fpr": realised,
            "max_val_score_change": val_shift,
            "max_score_change_same_stream_replay": noise,
            "rings": both.to_dicts(),
            "seconds": round(time.perf_counter() - t0, 1),
            "by_scenario": by_scenario.to_dicts(),
            "by_scenario_pattern": summarise(both, ["scenario", "pattern"], tags).to_dicts(),
        }
        print(
            f"{mdl['label']}: done in {time.perf_counter() - t0:.0f}s "
            f"(max val score change {val_shift:.2e}, same-stream replay noise {noise:.2e}, "
            f"realised test FPR {realised})",
            flush=True,
        )
        with pl.Config(
            tbl_rows=30, tbl_cols=12, tbl_width_chars=200, tbl_formatting="ASCII_MARKDOWN"
        ):
            print(
                by_scenario.select(
                    "scenario",
                    "rings",
                    "recall_k1@1%",
                    "recall_k2@1%",
                    "recall_k1@0.1%",
                    "recall_k2@0.1%",
                    "recall_k2@test 1%",
                    "recall_k2@test 0.1%",
                    "median_ttd_h@0.1%",
                    "caught_before_end@0.1%",
                ),
                flush=True,
            )

    out = Path(cfg.get("results_dir", "results")) / f"{cfg['name']}.json"
    out.write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    return result


if __name__ == "__main__":
    for p in sys.argv[1:]:
        run(p)
