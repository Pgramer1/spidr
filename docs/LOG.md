# SPIDR project log

Observations, measured figures and changes of plan, dated, with the newest entry first.

## 2026-12-20 · Phase 1b: real data and tabular baselines (features 01 ✅, 02 ✅)

**Data figures**
- **Elliptic:** 203,769 nodes, 234,355 edges, 4,545 illicit / 42,019 licit / 157,205 unknown.
  - **0 cross-time-step edges**, which confirms that a temporal GNN has nothing to use there.
  - Illicit rate among labeled nodes: train (steps 1–29) 10.9%, val (30–34) 16.8%, test (35–49) 6.5%.
- **IBM HI-Small:** 5,078,345 transfers, 515,088 accounts, Sept 1–18 2022, 0.102% laundering (5,177).
  - 370 attempts: BIPARTITE 49, CYCLE 54, FAN-IN 40, FAN-OUT 48, GATHER-SCATTER 51, RANDOM 41, SCATTER-GATHER 44, STACK 43.
  - All 3,209 pattern rows match a transfer, but **only 62% of laundering transfers belong to a listed attempt**, so ring-level recall covers a subset of the positives.
  - 11.6% of transfers are self-transfers.
- **IBM LI-Small:** 6,924,049 transfers, 705,907 accounts, 0.051% laundering. 117 attempts, all 1,023 rows matched, and only 29% of laundering transfers are in an attempt.
- **Licenses:** Elliptic is CC BY-NC-ND 4.0, so never redistribute it; the public demo uses IBM data only. IBM AML is CDLA-Sharing 1.0.

**Finding: the AMLworld simulation tail**
- After Sept 10, normal activity stops while laundering chains finish.
  - HI-Small: Sept 11–18 has 1,108 transfers, 59% of them laundering, which is **36% of the test positives under a naive split**.
  - LI-Small: 223 transfers, 60% laundering.
- Keeping the tail would inflate every metric. `prepare.tail_start` drops the trailing days whose volume is below 1% of the median day, before the 60/20/20 split.
- Resulting test laundering rates: HI 0.113% (train 0.075%, val 0.107%), LI 0.057%.

**Other changes**
- Dropped `weekday` from the IBM features: 2.5 weeks of data make it a proxy for the simulation schedule.
- **Cost metric redesigned.** Laundered amounts are extremely heavy-tailed: 10 test transfers carry 73% of the $507M laundered.
  - Uncapped, the cost was noisy (XGB $13.3M ± 3.3M) and degenerate (on LI, the cost-optimal threshold flagged 84% of transfers).
  - The loss per missed transfer is now capped at the train p90 of laundered amounts ($18.4k on HI, $17.6k on LI). The cost is now stable.

**Results (test; XGB mean ± std over 5 seeds; LR deterministic)**

| | PR-AUC | R@1%FPR | F1 | Cost |
|---|---|---|---|---|
| Elliptic LR (local) | 0.183 | 0.032 | 0.384 | |
| Elliptic XGB (local) | 0.776 ± 0.003 | 0.710 | 0.751 | |
| Elliptic XGB (local + agg) | 0.789 ± 0.001 | 0.740 | 0.761 | |
| HI-Small LR (tabular) | 0.015 | 0.088 | 0.039 | $2.42M |
| HI-Small XGB (tabular) | 0.068 ± 0.001 | 0.470 | 0.146 | $2.29M (no model: $8.94M) |
| LI-Small XGB (tabular) | 0.013 ± 0.000 | 0.268 | 0.049 | $2.65M (no model: $4.54M) |

**Observations**
- **The Elliptic shutdown reproduces sharply.** XGB illicit F1 averages 0.84–0.86 on steps 35–42 and 0.02–0.04 on steps 43–49.
  - LR partly recovers at steps 48–49 (F1 0.25–0.5) while XGB stays near 0, which suggests XGB overfits pre-shutdown patterns. Revisit in feature 11.
- The Elliptic aggregated neighbor features add only +0.013 PR-AUC. The top local feature (`local_52`) carries 31% of the gain.
- **IBM tabular-only is weak (PR-AUC 0.068).** Payment format (ACH carries 48% of the gain) and amount do most of the work. Laundering is defined by structure, so R1 graph features have plenty of headroom.
- LR is far below XGB everywhere. It's a floor, not a contender.
- XGB on 3M rows trains in about 10 s on the 4060.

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
