# 08 · Ring detector (Tier 2)

**Status:** ✅ Done · **Depends on:** 07

## Goal
Turn individual transaction alerts into **ring alerts**: groups of accounts acting together. Each ring alert carries a score, a pattern guess, and its member accounts and transfers.

## Design
- `stream/ring_detector.py` consumes `scores` and retains edges above the validation 1% threshold in a bounded graph. Every 2 s it grows a bounded component around accounts from new Tier-1 alerts, checks cycles and hubs, and emits qualifying rings to `ring_alerts`.
- The ring score is the mean of its top three Tier-1 edge scores. The [offline comparison](../LOG.md) showed a format-blind TGN gain on injected examples, lower recall on native rings at matched 0.1% FPR, and substantial same-stream replay variation. Live GNN rescoring is deferred until an incremental model shows a repeatable gain on native rings.
- Ring IDs merge across intervals: a new alert that touches an existing ring's accounts extends that ring.
- Pattern guess is rule-based on the topology (cycle closes → CYCLE, one sink with many sources → FAN-IN, and so on).

## Acceptance criteria
- [x] A ring update followed its triggering alert within 2.79 s in the held-out replay.
- [x] The seed-2 replay caught 180 of 320 injected attempts. At final emission, 81.8% of distinct ring IDs held at least two transfers from an attempt.
- [x] Tier-2 delay was 1.96 s p95 in the rerun (1.99 s in the first run), measured from triggering score to ring alert. See [ring_eval.json](../../results/ring_eval.json).

## Tests
- Hand-built subgraphs give the expected components, cycles and pattern guess.
- Ring merging across intervals.
