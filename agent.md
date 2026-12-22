# SPIDR handoff

Read [CLAUDE.md](CLAUDE.md) for project rules, the [roadmap](docs/ROADMAP.md) for feature status, and the [journal](docs/LOG.md) for measured results and decisions.

## Final project status

All roadmap features are complete, including both the offline and live portions of feature 11. The roadmap and [feature 10 spec](docs/features/10-benchmarks-and-writeup.md) record completion at `91937f6`. There is no remaining feature on the current roadmap.

- The stress reruns corrected the cross-model recall comparison at matched test false-positive rates. The offline report also records recall and realised test FPR at the deployable validation-fit thresholds. [Results tables](README.md#results) · [Matched-FPR helper](scripts/mfpr.py)
- With the ring detector and drift monitor running, the pipeline sustained 5,998 transfers/s at 51.3 ms p95 for 150 s, including a state snapshot. Tier 1 alone reached 9,988/s at 59.0 ms p95 in a 30 s step without a snapshot. Tier 2 uses Tier-1 scores and topology. It detected 180 of 320 injected attempts on held-out seed 2, with 1.96 s p95 delay from trigger score to ring alert. [Streaming benchmark](results/bench_latency.json) · [Ring evaluation](results/ring_eval.json)
- The score API measured 4.81 ms p95 inside Compose. Live PSI first flagged the HI-to-LI replay transition after 4.67 s. [API benchmark](results/bench_score.json) · [Drift results](results/drift_shift.json)
- The portfolio package includes the [technical write-up](reports/writeup.md), the [66-second walkthrough](reports/spidr-demo.mp4), and `make reproduce`. A run from a clean tracked-file copy reproduced the README tables, dashboard summary, and all three figures.

## Verified CI and deployment

- The Python and web jobs passed for `54e3b0d`. [GitHub Actions CI run](https://github.com/Pgramer1/spidr/actions/runs/50894092002)
- The latest verified Pages run deployed `c0361d2`, which has the same dashboard source, build workflow, and replay data as `54e3b0d`. The public page and its JavaScript returned HTTP 200. The published `results/summary.json` and `demo/session.json` matched the tracked files in `54e3b0d`. [GitHub Pages run](https://github.com/Pgramer1/spidr/actions/runs/50892587251) · [Public replay dashboard](https://pgramer1.github.io/spidr/)

## Local setup and future changes

Use the [README](README.md) for setup and replay commands. The original demo and isolated benchmark stacks were stopped after verification. On the handoff machine, Python 3.12.14 was restored under `.venv/runtime/` and used with `src` and the existing `.venv/Lib/site-packages` on `PYTHONPATH` to preserve the CUDA-enabled packages. Use UTF-8 for Python file I/O on Windows and keep XGBoost request-thread scoring at `nthread=1`. After an API schema change, run `python scripts/export_types.py` and then `npm run gen:types` in `web/`.

Inspect `git status` before staging. Run tests and Ruff before committing a finished feature to `main`, keep the commit focused, and record measured results and decisions in the journal. Keep datasets, model artifacts, and `.env` out of Git. Omit AI attribution from commits and PRs.
