# 04 · R2 static GNNs

**Status:** ⬜ not started · **Depends on:** 01, 02 (03 for IBM AML node features)

## Goal
Measure what message passing adds beyond hand-made graph features, on both datasets.

## Scope
- **Elliptic (node classification):** GraphSAGE and GAT, full-batch (about 200k nodes fits in 8 GB). Inputs are the local features, with and without the 72 aggregated features.
- **IBM AML (edge classification):** a GINe-style edge-feature GNN, with reverse message passing over directed edges. Ego IDs and port numbering are optional extras, following the Multi-GNN recipe (Egressy et al., 2024). PNA is the second variant. Neighbor sampling via PyG `LinkNeighborLoader`.

## Design
- `models/gnn_static.py`: model classes plus `train_node_clf` and `train_edge_clf`. Early stopping on val PR-AUC. Weighted BCE or focal loss for class imbalance.
- **Temporal correctness on IBM AML:**
  - Training uses only train-period edges.
  - Validation runs message passing over train+val edges up to each batch's time. Test works the same way over train+val+test.
  - Never pass messages over edges that come after the edge being scored. Enforce this with time-filtered sampling or by building per-period graphs.
- **Elliptic:** unknown-label nodes stay in the graph for message passing but are masked out of the loss and the metrics.
- Runs inside WSL2 (CUDA + PyG). Configs: `r2_elliptic_sage.yaml`, `r2_elliptic_gat.yaml`, `r2_ibm_gine.yaml`.

## Acceptance criteria
- [ ] R2 rows for both datasets (5 seeds).
- [ ] An IBM AML minority-class F1 that can be compared with the published Multi-GNN numbers. Cite the paper and state any differences in setup.
- [ ] A GNN embeddings + XGBoost hybrid on Elliptic as an extra row (this often beats either alone).
- [ ] Training time and inference time per 1k edges are logged, since the Tier-2 latency budget depends on them.

## Tests
- A smoke test on a tiny random graph: the forward pass runs and the loss decreases over 20 steps. It's skipped when torch isn't installed.
- A time-filter test: the sampled neighborhoods for an edge at time t contain no edges with timestamps > t.

## Risks
- Full-batch GAT memory on Elliptic. Fall back to neighbor sampling.
- The IBM AML graph has 5M edges. Use mini-batch edge sampling. Never use full-batch there.
