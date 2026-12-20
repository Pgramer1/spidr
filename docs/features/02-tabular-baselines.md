# 02 · R0 tabular baselines (logistic regression + XGBoost)

**Status:** ⬜ not started · **Depends on:** 01

## Goal
Every later rung has to beat a strong baseline that has no graph information. This feature builds it.

## Scope
- **Logistic regression** on the same features (standardized, `class_weight="balanced"`). It sets the floor, so we can see how much XGBoost itself adds.
- Elliptic: XGBoost on the 94 local features only.
- IBM AML: XGBoost on per-transfer fields only:
  - `amount_paid_usd` (plain and log)
  - currency pair, and a same-currency flag
  - payment format, hour of day, day of week
  - from-bank and to-bank as categoricals, and a same-bank flag
  - a self-transfer flag
- A random-forest sanity check on Elliptic (Weber et al. reported RF beating GCN there).

## Design
- `features/tabular.py`: `ibm_tabular_features(df) -> pl.DataFrame`. Every feature is a pure function of the row, with no history.
- `models/baselines.py`: `LogReg` and `XGB`, a thin wrapper with `fit(X, y, X_val, y_val)`, early stopping on val PR-AUC (`aucpr`), and `scale_pos_weight` from the train prevalence. It uses `device="cuda"` when a GPU is available (auto-detected). Saving to `.ubj` will come with the streaming work.
- Configs: `experiments/configs/r0_elliptic.yaml` and `r0_ibm.yaml`.
- Hyperparameters: a small Optuna or random search (about 30 trials) on val only. The chosen parameters are frozen in the config.

## Acceptance criteria
- [ ] LR and R0 XGBoost rows for both datasets appear in the results table (5 seeds, mean ± std).
- [ ] An Elliptic per-time-step illicit-F1 plot (`results/elliptic_per_step.png`) shows the collapse after step 43.
- [ ] Feature importances are saved for the write-up.
- [ ] IBM AML LI-Small R0 is run as a lower-prevalence check.

## Tests
- `ibm_tabular_features` is deterministic and has no lookahead. Shuffling the row order changes nothing after re-sorting.
- The XGB wrapper beats random on a synthetic separable dataset.

## Notes
- The Elliptic `x_local` already includes `time_step`. Train both with and without it: with no out-of-time variation in the test range, the model shouldn't rely on it.
