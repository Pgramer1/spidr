# 05 · R3 temporal GNN (TGN)

**Status:** ✅ done · **Depends on:** 04 · **Time box:** 3 days

## Goal
Test whether continuous-time memory improves on static message passing and windowed graph features for IBM AML.

## Scope
- IBM AML only (Elliptic has no cross-time-step edges).
- Primary: TGN using PyG `TGNMemory` + `TransformerConv` (the PyG `examples/tgn.py` pattern), adapted from link prediction to **edge classification** with edge features (USD amount, currency, format).
- Fallback, if the time box runs out: a windowed-snapshot GNN, meaning the R2 model run over a rolling window with an added time-encoding feature.

## Design
- `models/tgn.py`: chronological batches of 1000 transfers (about 5 minutes of stream). For each batch:
  1. Read the memories, applying each node's pending message (its latest earlier event) on the fly, so the GRU gets gradients from this batch's loss.
  2. Embed the endpoints with a `TransformerConv` over their 10 most recent earlier neighbours. The edge attributes are the transfer features, a time encoding and a direction flag.
  3. Classify from [z_src, z_dst, the target's edge features].
  4. *Then* commit the memory and insert the batch into the neighbour store. Within a batch, transfers never see each other.
- **The memory is vectorised.** Each node's pending message is one edge id, with last-message aggregation. PyG's `TGNMemory` keeps a Python dict per node and loops over nodes in every batch, which is too slow for 515k accounts. PyG's `LastNeighborLoader` (pure torch) supplies the neighbours.
- Cost on the 4060, batch 1000: training takes 24 µs per edge (about 90 s per epoch) and the eval replay 13 µs per edge, at 1.5 GB peak. Batch 200 is 5× slower.
- Train/val/test follow the same 60/20/20 chronological split. Memory is reset before training and carried through val into test, just as a deployed system would run.
- Ablations: TGN vs the R2 static GNN (the "temporal info" ablation), and memory dimension.

## Acceptance criteria
- [x] R3 rows for IBM AML. TGN with tabular features and with tabular + R1 features, 3 seeds each, plus a memory-32 ablation on 1 seed. The fallback wasn't needed.
- [x] Per-pattern breakdown, recorded by the harness for every IBM run as `test_recall_by_pattern@fpr0.01`. Memory alone does *not* help on CYCLE or STACK. Most of TGN + R1's gain is on laundering outside the listed attempts.
- [x] Inference cost is recorded (`inference_us_per_edge`): about 13 µs per transfer, or about 13 ms per 1k. That's fast enough to follow the stream in Tier 2.

## Tests
`tests/test_tgn.py` (skipped without torch):
- Training runs and the memory changes.
- Altering every transfer from batch k onward leaves the scores before batch k unchanged.
- Within a batch, altering the last transfer leaves its batch-mates' scores unchanged.

## Decision rule
If TGN fails to beat R1 (graph features + XGBoost) by a clear margin, beyond the seed std, Tier 2 uses the R2 static GNN and the write-up reports this as a finding.
