# 05 · R3 temporal GNN (TGN)

**Status:** ⬜ not started · **Depends on:** 04 · **Time box:** 3 days

## Goal
Test whether continuous-time memory improves on static message passing and windowed graph features for IBM AML.

## Scope
- IBM AML only (Elliptic has no cross-time-step edges).
- Primary: TGN using PyG `TGNMemory` + `TransformerConv` (the PyG `examples/tgn.py` pattern), adapted from link prediction to **edge classification** with edge features (USD amount, currency, format).
- Fallback, if the time box runs out: a windowed-snapshot GNN, meaning the R2 model run over a rolling window with an added time-encoding feature.

## Design
- `models/tgn.py`: chronological batches of transfers, with memory updated *after* each batch's predictions (no leakage). The classifier head takes [memory(u), memory(v), embedding, edge features].
- Train/val/test follow the same 60/20/20 chronological split. Memory is reset before training and carried through val into test, just as a deployed system would run.
- Ablations: TGN vs the R2 static GNN (the "temporal info" ablation), and memory dimension.

## Acceptance criteria
- [ ] An R3 row for IBM AML (at least 3 seeds, since TGN is slow) or the fallback's row, with the reason stated.
- [ ] A per-pattern breakdown: does temporal memory help most on CYCLE and STACK, the patterns that span longer time?
- [ ] Inference cost per 1k transfers is recorded, to decide whether TGN can sit in Tier 2.

## Tests
A smoke test: a few batches run, memory changes, and predictions for batch k don't change when batch k+1 is altered.

## Decision rule
If TGN fails to beat R1 (graph features + XGBoost) by a clear margin, beyond the seed std, Tier 2 uses the R2 static GNN and the write-up reports this as a finding.
