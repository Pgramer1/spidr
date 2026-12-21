# 10 · Benchmarks, results and write-up

**Status:** ✅ Complete · **Depends on:** all

## Goal
Turn the work into evidence a recruiter or interviewer can check in five minutes. That means the README results table, the latency numbers, and a short write-up with honest findings.

## Deliverables
- `bench/latency.py`:
  1. Drives the producer at fixed rates: 100, 500, 1k, 2k txn/s, and higher until p95 > 100 ms.
  2. Reads `scores` and computes end-to-end latency from `produced_at`.
  3. Reports p50/p95/p99 and sustained throughput. The [memory reading](../../results/stream_memory.json) records container use and serialized snapshot size after the seed-2 replay.
  4. Repeats in both single-message and micro-batch modes.

  Output goes to [bench_latency.json](../../results/bench_latency.json), with a [latency plot](../../results/stream_latency.png).
- `make reproduce` rebuilds the README tables, dashboard summary and plots from the versioned experiment measurements. Configs in `experiments/configs/` rerun the underlying experiments with the datasets and cached features.
- README:
  - Results tables: the ladder (LR, R0–R3 on both datasets, mean ± std), ablations, robustness (from 11), cost in dollars, latency, and ring recall by pattern.
  - The architecture diagram, [GIF preview](../../reports/spidr-demo.gif), [66-second recording](../../reports/spidr-demo.mp4) and public demo link.
  - "How to run".
- [Technical write-up](../../reports/writeup.md), ready for external publication:
  1. Problem and why graphs matter for AML.
  2. Setup and the leakage traps avoided (random splits, future edges, threshold tuning on test).
  3. The ladder results, where the gains came from, and the cost in dollars.
  4. Robustness: the Elliptic shutdown, the prevalence shift, and unseen patterns.
  5. Serving design and latency.
  6. Limitations and what to try next.

## Acceptance criteria
- [x] `make reproduce` from a clean tracked-file copy matched the README, dashboard summary and all three figures. Published measurements are sufficient for this report build.
- [x] The roadmap's portfolio figures are linked to measured results. Each latency figure identifies the benchmark that produced it.
- [x] The Python and web jobs passed for `54e3b0d`, including Ruff, pytest, the dashboard build and lint, Vitest, and Playwright on the replay build. [GitHub Actions run](https://github.com/Pgramer1/spidr/actions/runs/50894092002)
