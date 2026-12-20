# SPIDR project log

Observations, measured figures and changes of plan, dated, with the newest entry first.

## 2026-12-20 · Phase 1a: experiment harness
- **Built:**
  - `eval/harness.py`: config → (model × feature set × seed) → `results/<name>.jsonl`.
  - `eval/report.py`: mean ± std tables written into the README and `results/summary.json`.
  - `eval/cost.py`: dollar cost, $25 per alert review, loss rate 1.0.
  - `data/prepare.py`, `models/baselines.py` (LR, XGB) and `features/tabular.py` (26 + 2×N_currency features).
- **Fix:** the val-fitted thresholds used to sit at the *next-lower* validation score, so test flagged more than validation had chosen. Thresholds now sit just below the chosen cut (`np.nextafter`), for both F1 and cost.
- **XGBoost 3.4.1 trains on CUDA on the 4060** (auto-detected).
- `results/*.jsonl` are now committed, because the results are evidence.
- **Blocked:** the datasets need a Kaggle API token.

## 2026-12-20 · Phase 0: foundation and plan
- **Plan changes vs. the original idea:**
  - IEEE-CIS is swapped for IBM AML HI-Small, which has an account graph and ring-level labels.
  - Two-tier serving.
  - Additions: a logistic regression floor, cost in dollars, robustness experiments (time decay, HI→LI prevalence shift, held-out ring pattern), PSI drift monitoring, and TreeSHAP/GNNExplainer explanations.
  - The dashboard is React (not Streamlit), with a static replay build as the public demo.
  - Neo4j, MLflow, Grafana and device/merchant nodes are dropped (reasons in ROADMAP).
- **Built:** the Elliptic and IBM AML loaders (USD normalization, pattern→transfer attachment, `txn_id` tie-break), out-of-time splits and metrics. 19 tests pass on format-faithful fixtures.
- **Environment:** uv couldn't install CPython 3.11 on Windows, so we're on 3.12.14 (PyG supports it). RTX 4060 Laptop GPU, driver 581.86. WSL2 Ubuntu 24.04 + Docker Desktop are running. Node 24.21.
