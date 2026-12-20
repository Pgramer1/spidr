# 04 · R2 static GNNs

**Status:** ✅ done · **Depends on:** 01, 02 (03 for IBM AML node features)

## Goal
Measure what message passing adds beyond hand-made graph features, on both datasets.

## Scope
- **Elliptic (node classification):** GraphSAGE and GAT, full-batch (about 200k nodes fits in 8 GB). Inputs are the local features, with and without the 72 aggregated features.
- **IBM AML (edge classification):** a GINe-style edge-feature GNN with reverse message passing (in- and out-edges aggregated separately) and edge updates, following the Multi-GNN recipe (Egressy et al., 2024). Ego IDs, port numbering and PNA are left out: the causal chunked setup below already costs about 95 s per epoch, and the R1 ablations show most of the signal is 1-hop.

## Design
- `models/gnn_static.py`: `EllipticGNN` (SAGE / GAT / MLP control, jumping-knowledge readout), `GNNEmbeddingXGB` (hybrid) and `IBMEdgeGNN`. Early stopping on val PR-AUC. Weighted BCE.
- **Temporal correctness on IBM AML (causal chunking):**
  - The time-sorted stream is cut into 15-minute chunks. Transfers in chunk [t, t+15m) are classified from node embeddings computed on the window [t − 72h, t), i.e. only strictly earlier transfers. A target never sees itself, its chunk-mates, or the future.
  - Because edges are time-sorted, each window is a contiguous slice.
  - **Neighbour sampling:** the exact 2-hop neighbourhood was a median of 480k edges per chunk (hub accounts), which meant 930 ms per chunk and over 8 GB. Now each target endpoint keeps its 20 most recent window edges and each 1-hop neighbour keeps 10 (`recent_incident`). Node inputs are the log of the *true* window in/out degree, so hub information survives sampling. Aggregation is a mean.
  - Edge inputs are the tabular features plus edge age within the window. The classifier takes [h_u, h_v, target edge features].
  - Cost: 178 ms per chunk, 95 s per epoch, 5.2 GB peak on the 4060.
- **Elliptic:** unknown-label nodes stay in the graph for message passing but are masked out of the loss and the metrics.
- Runs natively on Windows: torch 2.11 + cu128 and torch_geometric 2.8 core (no compiled extensions needed). Configs: `r2_elliptic.yaml`, `r2_elliptic_controls.yaml`, `r2_ibm.yaml`.

## Acceptance criteria
- [x] R2 rows for both datasets. Elliptic uses 5 seeds. IBM uses 3 seeds, plus a 2-seed run with R1 features: training takes 18–36 minutes per seed, which is under the 3-seed minimum set for TGN-class models.
- [x] IBM AML minority F1 compared with AMLworld (Altman et al., 2023) Table 2, with the setup differences stated in LOG.md: our setup is causal, has no tail, and fits the threshold on val.
- [x] A GNN embeddings + XGBoost hybrid on Elliptic as an extra row. It did *not* beat XGB (0.581 vs 0.776).
- [x] Training time (`fit_seconds` and a per-epoch `train_log` in the results) and inference time (about 17 ms per 1k edges, batch) are logged.

## Tests
`tests/test_gnn.py` (skipped without torch):
- `recent_incident` matches a brute-force reference.
- With uncapped sampling, target embeddings equal the full-window computation exactly.
- **Causality:** perturbing transfers from a cut point onward leaves all earlier scores unchanged.
- Elliptic SAGE, GAT and embeddings run end to end.

## Risks
- Full-batch GAT memory on Elliptic. Fall back to neighbor sampling.
- The IBM AML graph has 5M edges. Use mini-batch edge sampling. Never use full-batch there.
