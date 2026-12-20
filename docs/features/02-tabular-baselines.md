# 02 · R0 tabular baselines (logistic regression + XGBoost)

**Status:** ✅ done · **Depends on:** 01

## Goal
Every later rung has to beat a strong baseline that has no graph information. This feature builds it.

## Scope
- **Logistic regression** on the same features (standardized, `class_weight="balanced"`). It sets the floor, so we can see how much XGBoost itself adds.
- Elliptic: XGBoost on the 94 local features only.
- IBM AML: XGBoost on per-transfer fields only:
  - `amount_paid_usd` (plain and log)
  - currency pair, and a same-currency flag
  - payment format, hour of day (weekday was dropped: with 2.5 weeks of data it mostly encodes the simulation schedule)
  - a same-bank flag. Bank IDs aren't used as categoricals: there are about 30k of them, and they'd mostly memorize the simulator's bank assignment.
  - a self-transfer flag

## Design
- `features/tabular.py`: `ibm_tabular_features(df) -> pl.DataFrame`. Every feature is a pure function of the row, with no history.
- `models/baselines.py`: `LogReg` and `XGB`, a thin wrapper with `fit(X, y, X_val, y_val)`, early stopping on val PR-AUC (`aucpr`), and `scale_pos_weight` from the train prevalence. It uses `device="cuda"` when a GPU is available (auto-detected). Saving to `.ubj` will come with the streaming work.
- Configs: `experiments/configs/r0_elliptic.yaml` and `r0_ibm.yaml`.
- Hyperparameters: sensible XGBoost defaults (lr 0.05, depth 6, subsample/colsample 0.8) with early stopping on val. Tune on val only if a rung comparison depends on it, so tuning effort doesn't decide the story.

## Acceptance criteria
- [x] LR and R0 XGBoost rows for both datasets appear in the results table (XGB: 5 seeds; LR is deterministic, so it gets 1 seed).
- [x] An Elliptic per-time-step illicit-F1 plot (`results/elliptic_per_step.png`) shows the collapse after step 43.
- [x] Feature importances (top 15 by total gain) are saved in every XGB result row.
- [x] IBM AML LI-Small R0 is run as a lower-prevalence check.

## Tests
- `ibm_tabular_features` is deterministic and has no lookahead. Shuffling the row order changes nothing after re-sorting.
- The XGB wrapper beats random on a synthetic separable dataset.

## Notes
- The Elliptic `x_local` already includes `time_step`. Train both with and without it: with no out-of-time variation in the test range, the model shouldn't rely on it.
