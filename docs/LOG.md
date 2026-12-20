# SPIDR project log

Observations, measured figures and changes of plan, dated, with the newest entry first.

## 2026-12-20 · Phase 2: online graph features + R1 (feature 03 ✅)

**Engine**
- `GraphState` (exact sliding-window eviction, O(1) per-account aggregates) plus `online.process`: advance, then featurize, then insert. 29 features in 7 groups.
- Verified feature by feature against a brute-force recomputation from the raw edge list, plus parity (replay = event-by-event), no-lookahead and bounded-memory tests.
- **Throughput (pure Python, single core):** 66k txn/s while the window fills, and about 28k txn/s with a full 72h window on HI-Small (≈1.45M edges in the window). The full HI-Small replay takes about 3 minutes. A 168h window holds about 3.2M edges, and LI-Small runs at about 23k txn/s.
  - That's about 0.04 ms per transfer for features, so the Tier-1 latency budget is dominated by Kafka and Redis, not by features.

**IBM AML HI-Small results (test, XGB, 5 seeds)**

| Features | PR-AUC | R@1%FPR | R@0.1%FPR | F1 | Cost |
|---|---|---|---|---|---|
| tabular (R0) | 0.068 ± 0.001 | 0.470 | 0.123 | 0.146 | $2.29M |
| graph only | 0.309 ± 0.007 | 0.593 | 0.447 | 0.383 | $3.35M |
| **tabular + graph (72h)** | **0.498 ± 0.002** | **0.757** | **0.561** | **0.543** | **$1.53M** |
| tabular + graph (24h window) | 0.422 ± 0.003 | 0.692 | 0.488 | 0.483 | $1.72M |
| tabular + graph (168h window) | 0.508 ± 0.005 | 0.736 ± 0.021 | 0.509 | 0.563 | $1.79M ± 0.17M |
| tabular + graph, no cycle | 0.493 ± 0.002 | 0.753 | 0.558 | 0.535 | $1.53M |
| tabular + 1-hop graph only | 0.484 ± 0.002 | 0.754 | 0.552 | 0.527 | $1.53M |
| LR tabular + graph | 0.020 | 0.306 | 0.086 | 0.044 | $2.93M |

- **Graph features lift PR-AUC 7.3× (0.068 → 0.498), F1 3.7× (0.146 → 0.543), and cut cost by 33% ($2.29M → $1.53M).** This is the headline R1 result.
- **LI-Small:** 0.013 → 0.145 PR-AUC (11×), R@1%FPR 0.268 → 0.569, cost $2.65M → $1.98M.
- **The two feature types are complementary.** Graph-only (0.309) and tabular-only (0.068) are each far below the combination.
- **Window:** 24h loses 0.076 PR-AUC. 168h gains only +0.010 PR-AUC but is *worse* at low FPR (R@0.1% 0.509 vs 0.561) and on cost, with higher variance, and it needs 2.2× the memory. **72h stays the default.**
- **Multi-hop structure adds a little.** Cycle features are worth +0.005 PR-AUC, and all multi-hop features together (twohop, scatter-gather, cycle) +0.014. Most of the signal is 1-hop velocity and counterparty behaviour.
- **Top features by gain:**
  - tabular + graph: ACH format 0.43, u_out_cnt_1h 0.08, pair_prev 0.07, u_out_uniq 0.05, u_out_cnt_24h 0.05, amount 0.04, cycle_len 0.03.
  - Graph-only: pair_prev 0.21, time since u's last out 0.11 and last in 0.09, u_passthrough 0.06, cycle_len 0.05.
  - Repeat pairs, burstiness and pass-through behaviour are what identify laundering.
- LR can't use the graph features well (0.020). They need non-linear interactions.

**Elliptic R1 (test, XGB, 5 seeds):** local 0.776 → + our graph (degree, PageRank, out-of-fold neighbour risk) 0.784 → + Elliptic's 72 aggregated features 0.789 → both 0.792 ± 0.002. Elliptic's signal is mostly in the node's own features, so graph information adds about +0.016.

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
