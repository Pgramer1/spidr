# 08 · Ring detector (Tier 2)

**Status:** ⬜ not started · **Depends on:** 04 or 05, 07

## Goal
Turn individual transaction alerts into **ring alerts**: groups of accounts acting together. Each ring alert carries a score, a pattern guess, and its member accounts and transfers.

## Design
- `stream/ring_detector.py` consumes `alerts`. It buffers alerts for a short interval (e.g. 2 s), then for each cluster of alerts:
  1. Expands a 2-hop subgraph around the flagged transfers from the current window graph. It reads from the processor's Redis snapshot or adjacency.
  2. Scores the subgraph's edges with the R2 (or R3) GNN on the GPU.
  3. Runs structure checks: weakly connected components of high-score edges, simple cycles (length ≤ 6), and fan-in/fan-out hubs.
  4. Emits to `ring_alerts`: `{ring_id, accounts, txn_ids, ring_score, pattern_guess, first_seen, detected_at}`.
- Ring IDs merge across intervals: a new alert that touches an existing ring's accounts extends that ring.
- Pattern guess is rule-based on the topology (cycle closes → CYCLE, one sink with many sources → FAN-IN, and so on).

## Acceptance criteria
- [ ] Ring alerts appear within a few seconds of the alert that completes an injected ring.
- [ ] Ring-level recall and precision on injected rings in the live demo stream are measured, not assumed.
- [ ] The Tier-2 latency (alert → ring alert) is reported separately from Tier 1.

## Tests
- Hand-built subgraphs give the expected components, cycles and pattern guess.
- Ring merging across intervals.
