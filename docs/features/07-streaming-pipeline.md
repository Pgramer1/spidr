# 07 · Streaming pipeline (Tier 1)

**Status:** ⬜ not started · **Depends on:** 02, 03 (an offline R1 model must exist first)

## Goal
Score every transfer from a live stream with the R1 model, at p95 < 100 ms end-to-end, while keeping a bounded graph.

## Scope
Redpanda, Redis, the replay producer, the processor, and Docker Compose. The ring detector is feature 08, the API and React dashboard are feature 09, and drift monitoring is feature 11.

## Design
- `docker-compose.yml`: `redpanda` (single node, dev mode), `redis`, `producer`, `processor`, `ring-detector`, `api` and `web` (React build served by nginx, which proxies `/api` to the API). One `docker compose up` starts everything.
- **Topics:** `txns`, `scores`, `alerts` and `ring_alerts`. Messages are JSON while prototyping; switch to msgpack if serialization shows up in profiles. Key = source account, which keeps per-account ordering inside a partition.
- `stream/producer.py`: replays an IBM AML period (optionally with injected rings) at `--speed` × real time or at a fixed `--rate` txn/s. It stamps each message with `produced_at` for latency measurement.
- `stream/processor.py`: a single consumer. For each message (or micro-batch):
  1. Featurizes against `GraphState`, then inserts (the same code as feature 03).
  2. Scores with the in-process XGBoost (`inplace_predict`).
  3. Writes hot account aggregates to Redis using a pipeline.
  4. Publishes to `scores`, and to `alerts` when the score crosses the threshold from the validation set. An alert's payload carries the top 5 TreeSHAP contributions, computed for alerts only.
  5. Updates the drift monitor (`monitoring/drift.py`, see 11). Drift state goes to Redis for the API.
  6. Every N seconds, snapshots `GraphState` to Redis or disk so a restart can resume.
- Config through environment variables / `.env`: window, threshold, model path, batch size.

## Acceptance criteria
- [ ] `docker compose up` on a clean machine starts the full stack with no manual steps (once data and model artifacts are present).
- [ ] Online scores match offline scores for the same replayed period. This is a parity check on about 10k transfers.
- [ ] p95 < 100 ms end-to-end at the chosen sustained rate. Record the maximum rate before p95 passes 100 ms.
- [ ] A processor restart restores state from the snapshot. Any gap in features is documented.

## Tests
An integration test (marked `slow`, needs Docker): produce 1k transfers, then assert that 1k scores arrive and that the alerts match the offline predictions.

## Risks
- The Python GIL limits throughput. Micro-batching (e.g. 50 ms or 256 messages) trades a little latency for much more throughput. Report both modes.
- Windows/WSL networking quirks with Redpanda's advertised listeners. Set both the internal and external listeners explicitly.
