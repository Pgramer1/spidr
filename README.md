# SPIDR

Streaming fraud-ring detection over an evolving transaction graph. Score transfers
against a bounded live graph, flag and explain laundering rings, and measure how
much the graph adds over tabular baselines in recall,
simulated cost and resilience to distribution shift.

> Status: **Serving, streaming and live monitoring complete**. With the ring detector and drift monitor running, the pipeline sustained 5,998 transfers/s at 51.3 ms p95 for 150 s, including a state snapshot. The read-only score API measured 4.81 ms p95 inside Compose. The [project journal](docs/LOG.md) reports the benchmarks, live drift test and matched-FPR results.
> Plan: [docs/ROADMAP.md](docs/ROADMAP.md) · Feature specs: [docs/features/](docs/features/)

[Open the replay dashboard](https://pgramer1.github.io/spidr/) · [Technical write-up](reports/writeup.md)

[![SPIDR replay preview](reports/spidr-demo.gif)](reports/spidr-demo.mp4)

[Watch the 66-second dashboard walkthrough](reports/spidr-demo.mp4)

## Design in one paragraph

Two tiers. **Tier 1 (inline):** an incremental graph-feature engine + XGBoost scores
every transaction off a Redpanda topic. **Tier 2 (async):** a ring detector expands
bounded components around flagged transfers, scores them using Tier-1 edge scores and emits ring alerts.
The offline and live paths share the feature engine and feature layout. Redpanda carries
transactions, scores, and alerts. Redis holds hot account, alert, ring, and drift summaries.
The windowed graph lives in process memory, with disk snapshots for recovery.
FastAPI serves dashboard data through REST and pushes stats, alerts, and ring updates over
Server-Sent Events. The static GitHub Pages build plays a recorded session without the backend.

```mermaid
flowchart LR
    Replay[Transaction replay] --> Tx[Redpanda txns]
    Tx --> Score[Tier 1 · graph features and XGBoost]
    Score --> Scores[Scores and transfer alerts]
    Scores --> Rings[Tier 2 · ring detection]
    Rings --> API[FastAPI · read replica and SSE]
    Scores --> API
    Score --> Redis[Redis · aggregate state and PSI]
    Redis --> API
    API --> Dashboard[React dashboard]
```

## Datasets

| Dataset | Role | Task |
|---|---|---|
| [Elliptic](https://www.kaggle.com/datasets/ellipticco/elliptic-data-set) | Offline benchmark (49 time steps, dark-market shutdown at step 43) | Node classification |
| [IBM AML (AMLworld)](https://www.kaggle.com/datasets/ealtman2019/ibm-transactions-for-anti-money-laundering-aml) | Streaming demo, temporal GNN, ring-level ground truth | Edge classification |

Download them with the Kaggle CLI. It needs your own Kaggle API token in
`~/.kaggle/kaggle.json`.

```bash
uv run --with kaggle kaggle datasets download ellipticco/elliptic-data-set -p data/raw/elliptic --unzip
uv run --with kaggle kaggle datasets download ealtman2019/ibm-transactions-for-anti-money-laundering-aml \
    -f HI-Small_Trans.csv -p data/raw/ibm_aml --unzip
uv run --with kaggle kaggle datasets download ealtman2019/ibm-transactions-for-anti-money-laundering-aml \
    -f HI-Small_Patterns.txt -p data/raw/ibm_aml --unzip
```

Elliptic files may land in a nested `elliptic_bitcoin_dataset/` folder. Pass that folder to `load_elliptic`.

The frozen HI-to-LI robustness experiment also needs `LI-Small_Trans.csv` and
`LI-Small_Patterns.txt` in `data/raw/ibm_aml/`. Download them from the same IBM AML dataset.

## Setup

```bash
uv sync                    # core: polars, xgboost, sklearn
uv run --extra stream pytest -m "not slow"   # include API tests without starting Docker
```

GNN experiments use the CUDA extra on Windows or WSL2. Run `uv sync --extra gnn`
and confirm GPU visibility with `uv run --extra gnn python -c "import torch; print(torch.cuda.is_available())"`.

To run the live stack after downloading IBM AML data, build the serving bundle and processor image.
Bundle creation caches the training features on its first run. Compose replays the HI-Small test period.

```bash
uv run python -m spidr.stream.bundle experiments/configs/serve_r1.yaml
docker compose build processor web
docker compose up
```

Open the [local dashboard](http://localhost:8080/) and [API docs](http://localhost:8000/docs).
For a fresh replay with the held-out synthetic rings, set
`SPIDR_PRODUCER_ARGS="--inject experiments/configs/demo_rings.yaml"` in the Compose
environment before starting the stack. The producer stops when the replay reaches the
end of the test period. The dashboard can still show buffered alerts and rings after that.

For a backend-free local preview, run `npm ci`, `npm run build:replay`, and
`npm run preview` in `web/`. Model training and evaluation configs live in `experiments/configs/`.

## Evaluation rules

- **Out-of-time splits only.** Elliptic trains on steps 1–29, validates on 30–34 and
  tests on 35–49. IBM AML is split chronologically 60/20/20, and cuts never split a timestamp.
- Headline metrics are **PR-AUC** and **recall at a fixed FPR** (1%, 0.1%). Minority-class
  F1 is included for comparison with published IBM AML baselines. Accuracy is never used.
- Deployable thresholds are fit on validation and applied to test. Model comparisons also report recall
  on the test ROC at a common FPR target.
- Ring-level recall (by pattern type) and time-to-detection are measured on IBM AML laundering attempts.

## Layout

```
src/spidr/
  data/      loaders + splits          eval/    metrics, harness
  features/  online graph features     models/  xgb, gnn, tgn
  synth/     ring injector             stream/  producer, processor, ring detector
  serve/     FastAPI (REST + SSE)      monitoring/ drift (PSI)
web/         React + TypeScript analyst dashboard
```

## Results

Run `make reproduce` to rebuild the tables, dashboard summary and figures from the
checked-in measurements. Run `uv run python -m spidr.eval.report` and
`uv run python -m spidr.eval.plots` directly on systems without Make.

<!-- results:start -->
**Elliptic**, test split (mean ± std over seeds)

| Model | Seeds | PR-AUC | R@1%FPR | R@0.1%FPR | R, val 1% thr | its test FPR | F1 |
|---|---|---|---|---|---|---|---|
| LR (local) | 1 | 0.183 ± 0.000 | 0.006 ± 0.000 | 0.000 ± 0.000 | 0.032 ± 0.000 | 5.3% | 0.384 ± 0.000 |
| XGB (local) | 5 | 0.776 ± 0.003 | 0.695 ± 0.007 | 0.632 ± 0.002 | 0.710 ± 0.004 | 1.5% | 0.751 ± 0.015 |
| XGB (local + time step) | 5 | 0.781 ± 0.001 | 0.711 ± 0.002 | 0.647 ± 0.002 | 0.731 ± 0.001 | 1.9% | 0.753 ± 0.021 |
| LR (local + agg) | 1 | 0.202 ± 0.000 | 0.000 ± 0.000 | 0.000 ± 0.000 | 0.147 ± 0.000 | 4.2% | 0.311 ± 0.000 |
| XGB (local + agg) | 5 | 0.789 ± 0.001 | 0.732 ± 0.002 | 0.698 ± 0.003 | 0.740 ± 0.002 | 1.9% | 0.761 ± 0.009 |
| XGB (local + our graph) | 5 | 0.784 ± 0.001 | 0.717 ± 0.002 | 0.644 ± 0.005 | 0.737 ± 0.003 | 2.1% | 0.753 ± 0.013 |
| XGB (local + agg + our graph) | 5 | 0.792 ± 0.002 | 0.727 ± 0.001 | 0.688 ± 0.005 | 0.738 ± 0.003 | 2.1% | 0.759 ± 0.019 |
| GraphSAGE (local) | 5 | 0.599 ± 0.033 | 0.457 ± 0.048 | 0.231 ± 0.056 | 0.521 ± 0.034 | 2.0% | 0.561 ± 0.027 |
| GAT (local) | 5 | 0.581 ± 0.052 | 0.368 ± 0.108 | 0.099 ± 0.026 | 0.619 ± 0.038 | 2.7% | 0.610 ± 0.044 |
| GraphSAGE (local + agg) | 5 | 0.445 ± 0.055 | 0.193 ± 0.075 | 0.056 ± 0.036 | 0.434 ± 0.026 | 2.6% | 0.520 ± 0.011 |
| GAT (local + agg) | 5 | 0.367 ± 0.014 | 0.119 ± 0.038 | 0.003 ± 0.003 | 0.310 ± 0.067 | 2.0% | 0.469 ± 0.024 |
| MLP, no graph (local) | 5 | 0.417 ± 0.099 | 0.133 ± 0.234 | 0.000 ± 0.000 | 0.663 ± 0.063 | 4.5% | 0.582 ± 0.067 |
| GraphSAGE emb + XGB (local) | 5 | 0.570 ± 0.033 | 0.413 ± 0.034 | 0.196 ± 0.101 | 0.534 ± 0.016 | 2.9% | 0.548 ± 0.016 |
| GraphSAGE emb + XGB (local + agg) | 5 | 0.484 ± 0.069 | 0.251 ± 0.083 | 0.141 ± 0.095 | 0.426 ± 0.060 | 2.7% | 0.488 ± 0.037 |

**IBM AML (HI-Small)**, test split (mean ± std over seeds)

| Model | Seeds | PR-AUC | R@1%FPR | R@0.1%FPR | R, val 1% thr | its test FPR | F1 | Cost (USD) | Cost, no alerts |
|---|---|---|---|---|---|---|---|---|---|
| LR (tabular) | 1 | 0.015 ± 0.000 | 0.086 ± 0.000 | 0.015 ± 0.000 | 0.088 ± 0.000 | 1.0% | 0.039 ± 0.000 | 2.42M ± 0.00M | 8.94M |
| XGB (tabular) | 5 | 0.068 ± 0.001 | 0.465 ± 0.004 | 0.137 ± 0.004 | 0.470 ± 0.006 | 1.0% | 0.146 ± 0.004 | 2.29M ± 0.06M | 8.94M |
| LR (tabular + graph) | 1 | 0.020 ± 0.000 | 0.199 ± 0.000 | 0.042 ± 0.000 | 0.306 ± 0.000 | 1.7% | 0.044 ± 0.000 | 2.93M ± 0.00M | 8.94M |
| XGB (graph only) | 5 | 0.309 ± 0.007 | 0.518 ± 0.003 | 0.414 ± 0.002 | 0.593 ± 0.007 | 2.3% | 0.383 ± 0.018 | 3.35M ± 0.21M | 8.94M |
| XGB (tabular + graph) | 5 | 0.498 ± 0.002 | 0.705 ± 0.004 | 0.508 ± 0.003 | 0.757 ± 0.006 | 1.5% | 0.543 ± 0.011 | 1.53M ± 0.03M | 8.94M |
| XGB (tabular + graph, 24h window) | 5 | 0.422 ± 0.003 | 0.652 ± 0.005 | 0.472 ± 0.005 | 0.692 ± 0.005 | 1.3% | 0.483 ± 0.002 | 1.72M ± 0.03M | 8.94M |
| XGB (tabular + graph, 168h window) | 5 | 0.508 ± 0.005 | 0.679 ± 0.031 | 0.520 ± 0.008 | 0.736 ± 0.021 | 1.9% | 0.563 ± 0.012 | 1.79M ± 0.17M | 8.94M |
| XGB (tabular + graph, no cycle) | 5 | 0.493 ± 0.002 | 0.698 ± 0.003 | 0.509 ± 0.002 | 0.753 ± 0.005 | 1.5% | 0.535 ± 0.003 | 1.53M ± 0.04M | 8.94M |
| XGB (tabular + 1-hop graph only) | 5 | 0.484 ± 0.002 | 0.700 ± 0.006 | 0.496 ± 0.005 | 0.754 ± 0.004 | 1.5% | 0.527 ± 0.002 | 1.53M ± 0.04M | 8.94M |
| Edge GNN (tabular edge features) | 3 | 0.378 ± 0.011 | 0.640 ± 0.005 | 0.427 ± 0.010 | 0.712 ± 0.009 | 1.7% | 0.440 ± 0.016 | 1.89M ± 0.08M | 8.94M |
| Edge GNN (tabular, 30-epoch budget) | 1 | 0.385 ± 0.000 | 0.648 ± 0.000 | 0.429 ± 0.000 | 0.695 ± 0.000 | 1.5% | 0.453 ± 0.000 | 1.86M ± 0.00M | 8.94M |
| Edge GNN (tabular + R1 graph edge features) | 2 | 0.470 ± 0.002 | 0.699 ± 0.003 | 0.531 ± 0.012 | 0.773 ± 0.008 | 1.9% | 0.496 ± 0.016 | 1.54M ± 0.02M | 8.94M |
| TGN (tabular edge features) | 3 | 0.394 ± 0.004 | 0.711 ± 0.004 | 0.454 ± 0.003 | 0.755 ± 0.007 | 1.5% | 0.443 ± 0.006 | 1.51M ± 0.06M | 8.94M |
| TGN (tabular + R1 graph features) | 3 | 0.428 ± 0.015 | 0.741 ± 0.008 | 0.513 ± 0.009 | 0.835 ± 0.002 | 2.2% | 0.447 ± 0.009 | 1.34M ± 0.06M | 8.94M |
| TGN (tabular, memory 32) | 1 | 0.417 ± 0.000 | 0.718 ± 0.000 | 0.450 ± 0.000 | 0.753 ± 0.000 | 1.4% | 0.459 ± 0.000 | 1.51M ± 0.00M | 8.94M |
| LR (tabular + graph, format-blind) | 1 | 0.008 ± 0.000 | 0.066 ± 0.000 | 0.020 ± 0.000 | 0.114 ± 0.000 | 1.8% | 0.018 ± 0.000 | 4.94M ± 0.00M | 8.94M |
| XGB (tabular, format-blind) | 5 | 0.008 ± 0.000 | 0.128 ± 0.003 | 0.028 ± 0.001 | 0.085 ± 0.037 | 0.6% | 0.028 ± 0.001 | 5.25M ± 0.12M | 8.94M |
| XGB (tabular + graph, format-blind) | 5 | 0.321 ± 0.017 | 0.535 ± 0.006 | 0.424 ± 0.006 | 0.627 ± 0.007 | 2.1% | 0.420 ± 0.006 | 2.64M ± 0.11M | 8.94M |
| TGN (tabular + R1 graph, format-blind) | 3 | 0.265 ± 0.042 | 0.557 ± 0.026 | 0.371 ± 0.034 | 0.802 ± 0.010 | 5.5% | 0.231 ± 0.040 | 2.61M ± 0.34M | 8.94M |
| Edge GNN (tabular + R1 graph, format-blind) | 2 | 0.301 ± 0.007 | 0.538 ± 0.001 | 0.370 ± 0.002 | 0.713 ± 0.016 | 4.5% | 0.250 ± 0.005 | 2.89M ± 0.04M | 8.94M |

**IBM AML (LI-Small)**, test split (mean ± std over seeds)

| Model | Seeds | PR-AUC | R@1%FPR | R@0.1%FPR | R, val 1% thr | its test FPR | F1 | Cost (USD) | Cost, no alerts |
|---|---|---|---|---|---|---|---|---|---|
| LR (tabular) | 1 | 0.005 ± 0.000 | 0.042 ± 0.000 | 0.010 ± 0.000 | 0.054 ± 0.000 | 1.1% | 0.013 ± 0.000 | 3.02M ± 0.00M | 4.54M |
| XGB (tabular) | 5 | 0.013 ± 0.000 | 0.258 ± 0.007 | 0.056 ± 0.005 | 0.268 ± 0.004 | 1.1% | 0.049 ± 0.004 | 2.65M ± 0.03M | 4.54M |
| XGB (tabular + graph) | 5 | 0.145 ± 0.003 | 0.502 ± 0.009 | 0.201 ± 0.003 | 0.569 ± 0.009 | 1.4% | 0.203 ± 0.010 | 1.98M ± 0.01M | 4.54M |

R@x%FPR: recall where the *test* ROC curve is at x% FPR, so every model is compared at the same false-positive rate (— = run predates this metric). R, val 1% thr: recall at the deployable threshold fit on validation for 1% FPR; its test FPR is what that threshold actually flags on test, which drifts differently per model.

### Offline robustness

**IBM AML HI-Small** (test split, frozen models)

| Rung | seeds | HI test PR-AUC | R@1% first → last 12h | LI PR-AUC | LI FPR @ HI 1% thr | LI precision @ HI 1% thr (HI) | CYCLE R@1% seen → held out | STACK R@1% seen → held out | format-blind PR-AUC | rings k2 (0.1% test FPR) ACH / mix / native | blind rings k2 (0.1% test FPR) ACH / mix / native |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Floor | 1 | 0.020 | 0.31 → 0.28 | 0.005 | 0.0290 | 0.005 (0.020) | 0.28 → 0.26 | 0.27 → 0.23 | 0.008 | — | — |
| R0 | 5 | 0.068 ± 0.001 | 0.36 ± 0.02 → 0.44 ± 0.02 | 0.011 ± 0.000 | 0.0108 ± 0.0002 | 0.014 ± 0.000 (0.049 ± 0.001) | 0.76 ± 0.02 → 0.77 ± 0.02 | 0.75 ± 0.02 → 0.75 ± 0.01 | 0.008 ± 0.000 | — | — |
| R1 | 5 | 0.498 ± 0.002 | 0.70 ± 0.02 → 0.80 ± 0.02 | 0.158 ± 0.002 | 0.0146 ± 0.0002 | 0.022 ± 0.000 (0.053 ± 0.001) | 0.93 ± 0.01 → 0.93 ± 0.01 | 0.93 ± 0.01 → 0.92 ± 0.00 | 0.321 ± 0.017 | 0.58 / 0.08 / 0.89 | 0.22 / 0.17 / 0.80 |
| R2 | 2 | 0.474 ± 0.018 | 0.73 ± 0.01 → 0.83 ± 0.01 | 0.144 ± 0.005 | 0.0199 ± 0.0002 | 0.017 ± 0.000 (0.041 ± 0.001) | 0.99 ± 0.01 → 0.99 ± 0.01 | 0.97 ± 0.00 → 0.95 ± 0.00 | 0.301 ± 0.007 | — | — |
| R3 | 3 | 0.386 ± 0.030 | 0.78 ± 0.01 → 0.87 ± 0.01 | 0.103 ± 0.013 | 0.0239 ± 0.0009 | 0.017 ± 0.001 (0.038 ± 0.001) | 0.99 ± 0.01 → 0.99 ± 0.01 | 1.00 ± 0.00 → 0.99 ± 0.01 | 0.265 ± 0.042 | 0.59 / 0.05 / 0.89 | 0.41 / 0.34 / 0.64 |
| R1 format-blind | 5 | 0.321 ± 0.017 | 0.53 ± 0.01 → 0.66 ± 0.02 | 0.066 ± 0.010 | 0.0209 ± 0.0008 | 0.011 ± 0.000 (0.032 ± 0.001) | 0.76 ± 0.02 → 0.78 ± 0.02 | 0.80 ± 0.02 → 0.78 ± 0.01 | — | — | — |

**Elliptic dark-market shutdown** (mean per-step test F1, val threshold)

| Model | Seeds | Steps 35–42 | Steps 43–49 |
|---|---|---|---|
| LR (local) | 1 | 0.515 ± 0.000 | 0.061 ± 0.000 |
| XGB (local) | 5 | 0.837 ± 0.013 | 0.036 ± 0.007 |
| XGB (local + time step) | 5 | 0.842 ± 0.019 | 0.032 ± 0.005 |
| LR (local + agg) | 1 | 0.421 ± 0.000 | 0.149 ± 0.000 |
| XGB (local + agg) | 5 | 0.858 ± 0.008 | 0.024 ± 0.002 |
| XGB (local + our graph) | 5 | 0.836 ± 0.011 | 0.022 ± 0.001 |
| XGB (local + agg + our graph) | 5 | 0.847 ± 0.016 | 0.020 ± 0.002 |
| GraphSAGE (local) | 5 | 0.641 ± 0.028 | 0.013 ± 0.007 |
| GAT (local) | 5 | 0.724 ± 0.039 | 0.018 ± 0.004 |
| GraphSAGE (local + agg) | 5 | 0.524 ± 0.019 | 0.047 ± 0.010 |
| GAT (local + agg) | 5 | 0.487 ± 0.055 | 0.024 ± 0.016 |
| MLP, no graph (local) | 5 | 0.711 ± 0.047 | 0.010 ± 0.009 |
| GraphSAGE emb + XGB (local) | 5 | 0.620 ± 0.027 | 0.015 ± 0.001 |
| GraphSAGE emb + XGB (local + agg) | 5 | 0.527 ± 0.032 | 0.023 ± 0.012 |

### Streaming latency

| Max batch | Ring detector | Step | Fastest passing rate (/s) | p50 | p95 | p99 |
|---:|---|---:|---:|---:|---:|---:|
| 1 | off | 30 s | 299.6 | 47.0 ms | 53.6 ms | 56.9 ms |
| 256 | off | 30 s | 9,988.4 | 28.1 ms | 59.0 ms | 89.3 ms |
| 256 | running | 30 s | 7,999.6 | 27.6 ms | 40.1 ms | 62.0 ms |
| 256 | running | 150 s | 5,998.4 | 34.5 ms | 51.3 ms | 407.5 ms |

The processor snapshots its state every 120 s, which briefly delays scoring. Only the steps longer than that are sure to include one.

After the seed-2 replay, the processor container used 933.4MiB with 1,351,711 live edges. The serialized snapshot occupied 68.3 MiB.

Read-only score API inside Compose, 1,000 warm requests. p95 round trip 4.81 ms, p95 server time 3.55 ms.

### Live ring replay

| Scenario | Attempts | Recall | Median time to detection (stream hours) |
|---|---:|---:|---:|
| camouflage_5 | 64 | 64.1% | 17.77 |
| default | 64 | 67.2% | 14.07 |
| format_mix | 64 | 7.8% | 35.38 |
| native | 88 | 53.4% | 9.42 |
| speed_6h | 64 | 59.4% | 2.12 |
| structuring | 64 | 82.8% | 15.67 |

### Injected ring recall by pattern

Default scenario, k=2 at matched 0.1% test FPR (seed 0).

| Pattern | XGB (tabular + graph) | TGN (tabular + graph) |
|---|---:|---:|
| BIPARTITE | 25.0% | 25.0% |
| CYCLE | 50.0% | 50.0% |
| FAN-IN | 50.0% | 50.0% |
| FAN-OUT | 25.0% | 50.0% |
| GATHER-SCATTER | 100.0% | 87.5% |
| RANDOM | 62.5% | 50.0% |
| SCATTER-GATHER | 87.5% | 87.5% |
| STACK | 62.5% | 75.0% |
<!-- results:end -->

Cost assumes $25 per alert review, with the loss per missed laundering transfer capped at the train-set 90th percentile of laundered amounts (about $18k). The threshold is fit on validation.

![Injected-ring recall by stress scenario](results/stress_sweeps.png)

![Elliptic per-step F1](results/elliptic_per_step.png)

![Streaming p95 latency across offered rates](results/stream_latency.png)
