# 01 · Data loading and evaluation harness

**Status:** ✅ done

## Goal
Get every dataset loaded with one call, split it out-of-time, and score models through one harness. Every later feature then reports numbers the same way.

## Scope
- In scope: Elliptic and IBM AML (HI-Small, and LI-Small as a check) loaders, USD normalization, attaching laundering-attempt patterns, splits, metrics, an experiment harness, and a results table generator.
- Out of scope: feature engineering (03) and models (02+).

## Design
- `data/elliptic.py`: `load_elliptic(root) -> EllipticData`. It returns `x_local` (94 = time step + 93), `x_agg` (72), and `y` (1 illicit, 0 licit, -1 unknown). `edge_index` is reindexed to 0..N-1.
- `data/ibm_aml.py`:
  - `load_transactions(root, variant)`: sorted by time, with a stable `txn_id` tie-break. Account node key = `"{bank}:{account}"`.
  - `estimate_usd_rates` and `add_usd_amounts`: exchange rates implied by cross-currency USD transfers. **Fit the rates on train only.**
  - `parse_patterns` and `attach_attempts`: give each transfer an `attempt_id` and `pattern`.
- `data/splits.py`:
  - Elliptic: train on steps 1–29, validate on 30–34, test on 35–49.
  - `chronological_split` 60/20/20, where a cut never splits a timestamp.
- `eval/metrics.py`: PR-AUC, `threshold_at_fpr`, recall and FPR at a threshold, `best_f1_threshold`, `ring_recall`, `time_to_detection`, `latency_summary`. `summarize()` fits thresholds on val and reports on test.
- `eval/cost.py`: **expected cost of errors in dollars**:
  - Cost = Σ over missed laundering transfers of `amount_usd × loss_rate` + `n_alerts × review_cost_usd`.
  - Starting assumptions: `review_cost_usd = 25` and `loss_rate = 1.0`. They live in config and are stated in the write-up.
  - Fit a cost-minimizing threshold on val and report the test cost for each model, plus the cost of flagging nothing.
  - IBM AML only, since Elliptic has no amounts.
- `eval/harness.py`:
  1. Takes a config (dataset, feature set, model, seeds).
  2. Runs train → val → test once per seed.
  3. Appends one JSON line per run to `results/<experiment>.jsonl`.
- `eval/report.py`: aggregates the JSONL files into mean ± std tables. It writes `results/summary.json` and rewrites the results block in the root README.
- `data/prepare.py`: builds (X, y, split, meta) per dataset and feature set. The IBM base frame (USD amounts with rates fit on train, attempts, split label) is cached at `data/features/ibm_<variant>_base.parquet`.

## Acceptance criteria
- [x] The loaders parse the real file formats (tested on fixtures that use the real headers and layout).
- [x] Splits are strictly out-of-time, ties never straddle a cut, and masks never overlap.
- [x] Metric functions match sklearn where sklearn has an equivalent.
- [x] Loaders run on the real downloads. Row counts and label rates are recorded in `docs/LOG.md`.
- [x] Every IBM AML pattern row matches a transfer: 3,209/3,209 in HI-Small and 1,023/1,023 in LI-Small.
- [x] The low-volume simulation tail is detected and excluded from evaluation (`prepare.tail_start`).
- [x] The harness and report produce tables end to end on synthetic raw files (`tests/test_harness.py`).
- [x] The cost metric is unit-tested on a hand-computed example, and the cost-minimizing threshold is checked against a sweep of 300 thresholds plus flag-all and flag-none.

## Tests
`tests/test_loaders.py`, `tests/test_splits.py`, `tests/test_metrics.py`. Add `tests/test_harness.py` with a random-score model.

## Open questions
- If a transfer belongs to several laundering attempts, the first attempt wins. In HI-Small the matched transfers equal the pattern rows, so overlaps are negligible.
