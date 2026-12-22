# 07 · Streaming pipeline (Tier 1)

**Status:** ✅ Done · **Depends on:** 02, 03 (an offline R1 model must exist first)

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
- [x] The Tier-1 Compose services start with prepared data and model artifacts. Fresh broker and Redis instances were used for the official sweeps.
- [x] Online and offline scores match. The in-process check matched 10,000 feature rows exactly. See [stream_parity.json](../../results/stream_parity.json).
- [x] The highest tested rates under 100 ms p95 were 9,988.4/s at 59.0 ms with batching and 299.6/s at 53.6 ms with batch size one, both in 30 s steps with Tier 1 alone. With the ring detector and drift monitor running, 5,998.4/s held 51.3 ms p95 over 150 s including a snapshot. See [bench_latency.json](../../results/bench_latency.json).
- [x] The processor restored its snapshot and resumed at the next Kafka offset. The first 1,000 scores after restart matched offline within `1e-6`.

## Tests
An integration test (marked `slow`, needs Docker): produce 1k transfers, then assert that 1k scores arrive and that the alerts match the offline predictions.

## Risks
- The Python GIL limits throughput. Micro-batching (e.g. 50 ms or 256 messages) trades a little latency for much more throughput. Report both modes.
- Windows/WSL networking quirks with Redpanda's advertised listeners. Set both the internal and external listeners explicitly.
