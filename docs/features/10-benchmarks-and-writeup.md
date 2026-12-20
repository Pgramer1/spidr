# 10 · Benchmarks, results and write-up

**Status:** ⬜ not started · **Depends on:** all

## Goal
Turn the work into evidence a recruiter or interviewer can check in five minutes. That means the README results table, the latency numbers, and a short write-up with honest findings.

## Deliverables
- `bench/latency.py`:
  1. Drives the producer at fixed rates: 100, 500, 1k, 2k txn/s, and higher until p95 > 100 ms.
  2. Reads `scores` and computes end-to-end latency from `produced_at`.
  3. Reports p50/p95/p99, sustained throughput and window memory.
  4. Repeats in both single-message and micro-batch modes.

  Output goes to `results/latency.jsonl`, with a plot.
- `make reproduce`: rebuilds every table and plot in `results/` from configs and cached features, and exports `results/*.json` for the dashboard's Results page.
- README:
  - Results tables: the ladder (LR, R0–R3 on both datasets, mean ± std), ablations, robustness (from 11), cost in dollars, latency, and ring recall by pattern.
  - The architecture diagram, the demo GIF and the public demo link.
  - "How to run".
- `reports/writeup.md` (about 1,500 words), also posted as a blog post or LinkedIn article:
  1. Problem and why graphs matter for AML.
  2. Setup and the leakage traps avoided (random splits, future edges, threshold tuning on test).
  3. The ladder results, where the gains came from, and the cost in dollars.
  4. Robustness: the Elliptic shutdown, the prevalence shift, and unseen patterns.
  5. Serving design and latency.
  6. Limitations and what to try next.

## Acceptance criteria
- [ ] A fresh clone, with data downloaded and `make reproduce` run, regenerates the README numbers.
- [ ] Every claim in the resume bullets is backed by a number in `results/`. Latency claims come only from `bench/latency.py` output.
- [ ] CI is green: Python unit tests and ruff, plus web build, lint, Vitest and Playwright on the replay build.
