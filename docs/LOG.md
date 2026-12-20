# SPIDR project log

Observations, measured figures and changes of plan, dated, with the newest entry first.

## 2026-12-20 · Phase 0: foundation and plan
- **Plan changes vs. the original idea:**
  - IEEE-CIS is swapped for IBM AML HI-Small, which has an account graph and ring-level labels.
  - Two-tier serving.
  - Additions: a logistic regression floor, cost in dollars, robustness experiments (time decay, HI→LI prevalence shift, held-out ring pattern), PSI drift monitoring, and TreeSHAP/GNNExplainer explanations.
  - The dashboard is React (not Streamlit), with a static replay build as the public demo.
  - Neo4j, MLflow, Grafana and device/merchant nodes are dropped (reasons in ROADMAP).
- **Built:** the Elliptic and IBM AML loaders (USD normalization, pattern→transfer attachment, `txn_id` tie-break), out-of-time splits and metrics. 19 tests pass on format-faithful fixtures.
- **Environment:** uv couldn't install CPython 3.11 on Windows, so we're on 3.12.14 (PyG supports it). RTX 4060 Laptop GPU, driver 581.86. WSL2 Ubuntu 24.04 + Docker Desktop are running. Node 24.21.
