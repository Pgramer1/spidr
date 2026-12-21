# 11 · Robustness, drift monitoring and explainability

**Status:** ✅ Offline robustness and live monitoring complete · **Depends on:** 02, 03, 04 (the experiments); 07, 09 (the live monitoring)

## Goal
Show that the system holds up, or fails in a way we can see coming, when fraud changes. Every alert should also carry a reason an analyst can act on.

## 1. Distribution-shift experiments (offline)
The shift experiments use frozen models and validation-fit thresholds. Cross-model format-blind and stress comparisons use recall at matched test FPR.

| Experiment | How | What it shows |
|---|---|---|
| Performance over time | IBM AML test period cut into daily windows. Elliptic per time step. | How fast performance decays without retraining. |
| Elliptic dark-market shutdown | Steps 43+ vs 35–42 | How models react to a sudden regime change in the real world. |
| Prevalence shift | Train and set thresholds on HI-Small, then test on LI-Small (much lower laundering rate). | Whether precision and alert volume blow up when fraud gets rarer. |
| Format-blind model | Retrain R1 (and TGN) without payment-format features, then rerun the feature 06 stress test. | Every AMLworld attempt is ACH, and format-mix rings are caught only about 15% of the time (feature 06). This measures how much of the graph lift survives without that dataset artifact. |
| Unseen ring pattern | Hold out one pattern type (e.g. CYCLE, then STACK) from the training labels. Those transfers stay in the graph but leave the loss. Then measure ring recall on that pattern in test. | Whether graph features and GNNs catch fraud *structures* they never saw labeled. This is the key argument for graph methods. |

The IBM AML table covers LR and R0–R3 across the shift and format-blind experiments. Its stress columns describe the XGB and TGN models that ran on the injected streams. The Elliptic shutdown table covers the Elliptic models. Generate both tables with `uv run python -m spidr.eval.robustness --table`.

## 2. Drift monitoring (online)
- `monitoring/drift.py`:
  - Reference histograms (fixed bins) are taken from the validation period for the model score and the top 10 features by importance.
  - Online, a bounded window keeps the last 10,000 values per feature. PSI against the fixed reference is computed every five seconds once the window fills.
  - Also tracked: the alert rate and the mean score.
- PSI < 0.1 is stable, 0.1–0.25 is a warning, and > 0.25 means drift. The thresholds live in config.
- The processor updates the drift state, and the API serves it at `/api/drift` and as gauges on `/metrics`.
- **Demo:** `bench/drift_shift.py` feeds HI-Small followed by LI-Small into a fresh HI-Small processor. It advances LI timestamps past the HI segment and uses a disjoint account namespace. The monitored stream shift therefore includes graph cold-start effects.

## 3. Explainability
- **Per transaction:** XGBoost TreeSHAP via `predict(..., pred_contribs=True)`. Only alerts are explained, which keeps the scoring path fast. The alert payload carries the top 5 contributions (feature, value, contribution).
- **Per ring:** the UI weights edges with the Tier-1 scores used by the detector. GNNExplainer is deferred with GNN rescoring.
- **Global:** a SHAP summary of the R1 model, and the importance of graph vs tabular feature groups, for the write-up.

## Acceptance criteria
- [x] The robustness table covers the ladder across decay, prevalence shift, held-out patterns and format blindness. Results are in [x2_robustness.json](../../results/x2_robustness.json) and [x1_format_blind.jsonl](../../results/x1_format_blind.jsonl).
- [x] The unseen-pattern results and matched-FPR correction are recorded in the [project journal](../LOG.md).
- [x] Live drift was flagged 4.67 s after the HI-to-LI switch. The score and three features exceeded 0.25 PSI in the first observed report. See [drift_shift.json](../../results/drift_shift.json).
- [x] Transfer alert details show their top TreeSHAP contributions. Ring details show the edge scores that determine the ring score.

## Tests
- PSI is 0 for identical distributions and increases with shift (checked against a hand-computed example). Empty bins are handled with epsilon smoothing.
- Drift windows stay bounded in memory.
- The contributions returned for an alert add up to the raw margin (TreeSHAP's additivity property).
