# SPIDR roadmap

**Pitch:** a streaming fraud-ring detector. It scores every transaction against a live, bounded transaction graph in under 100 ms, flags laundering rings, and explains its alerts. Honest benchmarks show how much the graph adds over tabular baselines, in accuracy, in dollars and under distribution shift.

**Goal:** a portfolio project for fintech internships (a mix of ML engineering and data science). The work is full-time for about 4–5 weeks on Windows + WSL2 + Docker with an RTX 4060 (8 GB).

The ML pipeline and its evaluation are the main selling point. The dashboard exists to make them visible.

## Architecture

```
IBM AML replay / ring injector
        │
        ▼
Redpanda topic: txns
        │
        ▼
processor (Tier 1, inline, p95 < 100 ms)
  ├─ bounded in-memory window graph ──► online graph features
  ├─ XGBoost score (+ TreeSHAP contributions for alerts)
  ├─ drift monitor (PSI)
  ├─ Redis: account aggregates, drift state, graph snapshots
  └─► topics: scores, alerts
                      │
                      ▼
ring_detector (Tier 2, async)
  ├─ bounded component around flagged transfers
  ├─ Tier-1 edge scores + cycle / hub detection
  └─► topic: ring_alerts
                      │
                      ▼
FastAPI  (/api/stream SSE, alerts, rings, explain, drift, score, /metrics)
                      │
                      ▼
React analyst dashboard  (Live · Alerts · Rings · Monitoring · Results)
  └─ replay build ──► GitHub Pages public demo
```

## Stack

| Area | Choice |
|---|---|
| Data / ML | Python 3.12, Polars, scikit-learn, XGBoost, PyTorch Geometric (WSL2 + CUDA) |
| Streaming / state | Redpanda, Redis |
| Serving | FastAPI (REST + Server-Sent Events), Pydantic |
| Frontend | Vite, React, TypeScript, Tailwind CSS, TanStack Query, Recharts, Cytoscape.js |
| Explainability | XGBoost TreeSHAP (`pred_contribs`); GNNExplainer deferred with GNN rescoring |
| Infra / CI | Docker Compose, nginx, GitHub Actions, GitHub Pages |
| Tooling | uv, ruff, pytest; npm, ESLint, Vitest, Playwright |

## Key decisions (and why)

| Decision | Why |
|---|---|
| Use IBM AML (AMLworld) as the second dataset, not IEEE-CIS | It has an account-to-account graph, timestamps, labeled laundering patterns, and published GNN baselines. IEEE-CIS has no real graph. |
| Elliptic is used offline only | Its edges never cross time steps, so it gives a temporal GNN nothing to learn from. Its step-43 dark-market shutdown is a robustness case study. |
| Two-tier serving | Inline scoring stays cheap and fast, while the expensive ring analysis runs asynchronously. Production fraud stacks work this way. |
| One feature engine for offline and online | Training features come from replaying history through the online engine, so offline and online features can't drift apart. |
| Build the offline ladder before streaming | A pipeline has nothing worth serving until the models have numbers. |
| Report dollar cost and robustness, not just PR-AUC | Fraud teams decide in dollars and alert volume, and fraud keeps changing. |
| React dashboard with a static replay build | A real analyst UI, plus a public demo that needs no running servers. |
| No Neo4j | A graph database adds a network hop to every lookup. A bounded in-memory window is faster for sub-100 ms scoring. |
| No MLflow / Grafana | Results are versioned JSONL rendered to tables in git, and the React Monitoring page covers live metrics. `/metrics` stays in Prometheus format, so Grafana can be added later if needed. |
| No device / merchant nodes | Neither dataset has them, and we don't fabricate data. The graph is account-to-account. |
| Report negative results | If graph features + XGBoost beat the GNN at lower latency, the write-up says so. |

## Milestones

Feature specs live in [`docs/features/`](features/). Status key: ⬜ not started · 🟨 in progress · ✅ done.

| # | Feature | Days | Status |
|---|---|---|---|
| 01 | [Data loading, evaluation harness, cost metric](features/01-data-and-evaluation.md) | 1–3 | ✅ |
| 02 | [Tabular baselines (LR + XGBoost)](features/02-tabular-baselines.md) | 3–5 | ✅ |
| 03 | [Online graph feature engine + R1](features/03-online-graph-features.md) | 6–9 | ✅ |
| 04 | [R2 static GNNs](features/04-static-gnn.md) | 8–10 | ✅ |
| 05 | [R3 temporal GNN (TGN)](features/05-temporal-gnn.md) | 11–13 | ✅ |
| 06 | [Synthetic ring injector + ring-level evaluation](features/06-ring-injector.md) | 12–14 | ✅ |
| 11 | [Robustness experiments](features/11-robustness-and-monitoring.md) (offline part) | 14–15 | ✅ |
| 07 | [Streaming pipeline (Tier 1)](features/07-streaming-pipeline.md) | 15–17 | ✅ |
| 08 | [Ring detector (Tier 2)](features/08-ring-detector.md) | 17–18 | ✅ |
| 09 | [Serving API + React dashboard](features/09-serving-and-dashboard.md) | 18–21 | ✅ |
| 11 | [Drift monitoring + explainability](features/11-robustness-and-monitoring.md) (live part) | 20–21 | ✅ |
| 10 | [Benchmarks, results and write-up](features/10-benchmarks-and-writeup.md) | 22–23 | ✅ |

Days overlap where two features can be worked on in parallel.

**The minimum viable project is 01–03:** baselines and graph features, fully evaluated. Everything after builds on it.

**If time runs short, cut in this order:**
1. Use the TGN fallback (a snapshot GNN).
2. Drop the GNNExplainer ring explanations.
3. Drop the Results page in the UI (the README has the same tables).

Never cut the evaluation rigor.

## Modeling ladder (the story)

| Rung | Elliptic (node classification) | IBM AML (edge classification) |
|---|---|---|
| Floor | Logistic regression | Logistic regression |
| R0 tabular | XGBoost on the 94 local features | XGBoost on per-transfer fields |
| R1 graph features | + the 72 aggregated features + our own (degree, PageRank, propagated score) | + windowed fan-in/fan-out, velocity, 2-hop flows, cycle counts, scatter-gather |
| R2 static GNN | GraphSAGE, GAT | GINe/PNA with edge features + reverse message passing |
| R3 temporal | per-time-step analysis only | TGN (time-boxed), fallback: windowed-snapshot GNN |

## Headline metrics

- PR-AUC, and recall at FPR 1% and 0.1% (thresholds fit on validation). Minority-class F1 is also reported.
- Expected cost in dollars: missed laundered amount plus analyst review cost per alert.
- Ring-level recall by pattern type, and median time-to-detection.
- Robustness: decay over time, prevalence shift (HI → LI), and recall on held-out ring patterns.
- Serving: p50/p95/p99 end-to-end latency, throughput (txn/s), and window memory.
- Every model number is the mean ± std over seeds.

## Measured portfolio results

- With the ring detector and drift monitor running, the pipeline sustained 5,998 transfers/s at 51.3 ms p95 for 150 s, including a state snapshot. Tier 1 alone reached 9,988/s at 59.0 ms p95 in a 30 s step. Online graph features lifted HI-Small XGBoost PR-AUC from 0.068 to 0.498. [Benchmark](../results/bench_latency.json) · [XGB results](../results/r1_ibm.jsonl)
- The seed-2 detector caught 180 of 320 injected attempts. The wall-clock delay from the trigger score to the ring alert was 1.96 s p95. [Ring results](../results/ring_eval.json)
- The score API ran at 4.81 ms p95 inside Compose. Live PSI flagged the HI-to-LI transition after 4.67 seconds. [API benchmark](../results/bench_score.json) · [Drift results](../results/drift_shift.json)

## Out of scope

- Real customer data. Online learning or retraining loops. Multi-node Kafka or Redis clusters. User accounts or auth on the dashboard.
