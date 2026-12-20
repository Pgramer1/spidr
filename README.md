# SPIDR

Streaming fraud-ring detection over an evolving transaction graph: score each
transaction in < 100 ms against a bounded live graph, flag and explain laundering
rings, and measure honestly how much the graph adds over tabular baselines, in
accuracy, in dollars and under distribution shift.

> Status: **Day 1** — data loaders, out-of-time splits and evaluation metrics, with tests.
> Plan: [docs/ROADMAP.md](docs/ROADMAP.md) · Feature specs: [docs/features/](docs/features/)

## Design in one paragraph

Two tiers. **Tier 1 (inline):** an incremental graph-feature engine + XGBoost scores
every transaction off a Redpanda topic. **Tier 2 (async):** a ring detector expands
subgraphs around flagged transfers, scores them with a GNN and emits ring alerts.
Training features are produced by replaying history through the *same* online feature
engine, so offline and online features can't drift apart. A FastAPI backend streams
scores, explained alerts, ring alerts and drift metrics to a React analyst dashboard.
A static replay build of the dashboard serves as the public demo.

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

## Setup

```bash
uv sync                    # core: polars, xgboost, sklearn
uv run pytest              # tests run on tiny fixtures, no downloads needed
```

GNN work runs in WSL2 with CUDA. In WSL, run `uv sync --extra gnn`, then confirm
the GPU is visible with
`uv run python -c "import torch, torch_geometric; print(torch.cuda.is_available())"`.

## Evaluation rules

- **Out-of-time splits only.** Elliptic trains on steps 1–29, validates on 30–34 and
  tests on 35–49. IBM AML is split chronologically 60/20/20, and cuts never split a timestamp.
- Headline metrics are **PR-AUC** and **recall at a fixed FPR** (1%, 0.1%). Minority-class
  F1 is included for comparison with published IBM AML baselines. Accuracy is never used.
- Thresholds are fit on validation and applied to test.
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

_Filled in as each rung of the modeling ladder lands._

| Model | Elliptic PR-AUC | Elliptic R@1%FPR | IBM AML PR-AUC | IBM AML R@1%FPR |
|---|---|---|---|---|
| Logistic regression | | | | |
| R0 XGBoost (tabular) | | | | |
| R1 + graph features | | | | |
| R2 static GNN | | | | |
| R3 temporal GNN | — | — | | |
