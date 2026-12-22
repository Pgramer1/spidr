# CLAUDE.md

SPIDR is a streaming fraud-ring detector. It scores transactions against a bounded, evolving transaction graph in under 100 ms and benchmarks graph models against tabular baselines. It's a portfolio project, so correctness of the evaluation and honesty of the results matter more than speed of delivery.

- Plan and status: [docs/ROADMAP.md](docs/ROADMAP.md)
- Per-feature specs (goal, design, acceptance criteria): [docs/features/](docs/features/)

Before starting a feature, read its spec. When you finish one, tick its acceptance criteria and update its status in both the spec and the ROADMAP table.

**[docs/LOG.md](docs/LOG.md) is the project journal.** As work proceeds, record observations, measured figures, surprises and changes of plan there, dated, with the newest entry first. The write-up is built from it. Don't create other markdown files unless they're truly needed.

## Commands

```bash
uv sync                      # core deps (Windows or WSL)
uv sync --extra gnn          # torch (CUDA 12.8 wheels) + PyG core; works natively on Windows
uv sync --extra stream       # kafka client, redis, fastapi
uv run pytest                # all tests use tiny fixtures; no datasets needed
uv run pytest -m "not slow"  # skip Docker/integration tests
uv run ruff check . --fix
uv run ruff format .

# web dashboard (in web/)
npm install
npm run dev                  # VITE_DATA_SOURCE=live (needs the API) or replay (no backend)
npm run build && npm run lint && npm test
npx playwright test          # smoke test against the replay build

docker compose up            # full stack: redpanda, redis, producer, processor, ring-detector, api, web
```

The datasets go in `data/raw/elliptic/` and `data/raw/ibm_aml/` (see README). `data/` is gitignored. Never commit data, model artifacts (`*.ubj`, `*.pt`) or `.env`.

## Layout

```
src/spidr/
  data/      loaders (elliptic.py, ibm_aml.py), splits.py
  features/  graph_state.py (sliding-window multigraph), online.py (incremental features), tabular.py
  models/    baselines.py (LR, XGBoost), gnn_static.py, tgn.py
  eval/      metrics.py, harness.py, report.py
  synth/     ring injector
  stream/    producer.py, processor.py, ring_detector.py
  monitoring/ drift.py (PSI)
  serve/     api.py (FastAPI: REST + SSE)
web/        React + TypeScript dashboard (Vite); src/data/ has LiveSource and ReplaySource
bench/  scripts/  experiments/configs/  results/  reports/  tests/
```

## Non-negotiable rules (evaluation correctness)

1. **Out-of-time splits only.** Use `spidr.data.splits`. Never use random splits, and never use `train_test_split` on transactions.
2. **Thresholds and hyperparameters are fit on validation only.** Test data is touched once per final run. Use `eval.metrics.summarize()`, which enforces this.
3. **No future information in features.** For each transfer: featurize first, then insert into the graph state. Order transfers by `(timestamp, txn_id)`. `txn_id` is the tie-break within a minute.
4. **No message passing over future edges** in GNNs on IBM AML.
5. **One feature engine.** Offline training features come from replaying the stream through `features/online.py`. Never write a separate "batch version" of a graph feature.
6. **Fit USD exchange rates on train data only** (`ibm_aml.estimate_usd_rates`).
7. **Headline metrics are PR-AUC and recall at a fixed FPR.** Never report accuracy. Report mean ± std over seeds (5 for fast models, at least 3 for TGN).
8. **Report negative results.** If a simpler model wins, the results say so.
9. **Keep the graph bounded.** Every graph structure needs a window or an eviction policy, plus a cap on search fan-out.
10. **Keep the hot path fast.** Compute explanations (TreeSHAP) for alerts only. GNNExplainer runs only on demand. Nothing slow goes inline in the processor.
11. **Claim only measured numbers.** Latency and throughput claims come from `bench/latency.py` output, not estimates.

## Code conventions

- Python 3.11–3.12 with type hints. Polars for data frames (not pandas, unless a library needs it). NumPy arrays at model boundaries.
- Pure functions where possible. Config comes from YAML in `experiments/configs/`, not hardcoded constants in scripts.
- Every feature or metric gets a unit test on a hand-built fixture. Leakage-sensitive code (features, splits, samplers) also gets a test proving it can't see the future.
- Tests that need torch, Docker or the real datasets are marked or skipped (`pytest.importorskip("torch")`, `@pytest.mark.slow`) so CI stays fast.
- Keep modules small and focused. Don't add abstractions for hypothetical future needs.
- Frontend: TypeScript strict mode and function components. API types are generated from FastAPI's OpenAPI schema (`web/src/api/types.ts`); never hand-write them. Every page must work in both live and replay modes. The UI is secondary to the ML, so keep it clean and simple.

## Environment notes

- The dev machine runs Windows 11 with WSL2 (Ubuntu 24.04), Docker Desktop and an RTX 4060 Laptop GPU (8 GB).
- Everything, GNNs included, runs natively on Windows: torch cu128 + PyG core, no compiled PyG extensions. WSL2 is only needed if pyg-lib becomes necessary (e.g. for TGN sampling).
- XGBoost uses `device="cuda"` when available and falls back to CPU.

## Git

- Branch: `main`. Remote: `origin` → https://github.com/Pgramer1/spidr.git
- **Do not add Claude (or any AI) as a co-author in commits.** No `Co-Authored-By: Claude ...` trailer and no "Generated with Claude Code" lines in commit messages or PR descriptions.
- **Commit and push to `main` when each feature or phase is finished** (standing instruction from the user). Tests and ruff must pass first. Use small, focused commits with imperative subject lines (e.g. `Add online cycle-count feature`).
