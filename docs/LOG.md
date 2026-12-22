# SPIDR project log

Observations, measured figures and changes of plan, dated, with the newest entry first.

## 2026-12-22 · Review: full-pipeline benchmark, delivery fix, bounded cycle search

- **The 9,988/s figure covers Tier 1 alone.** The ring detector was off, the run predates the drift monitor, and none of the processor's 120 s snapshots fell inside those steps. New runs keep the ring detector and drift monitor on, each on an isolated broker with a copy of the warm snapshot. [Benchmark records](../results/bench_latency.json)

| Rate | Length | Snapshot in the run | p50 / p95 / p99 | Ring delay p95 |
|---:|---:|---|---:|---:|
| 5,994.8/s | 30 s | no | 31.7 / 45.9 / 65.0 ms | 1.82 s |
| 7,999.6/s | 30 s | no | 27.6 / 40.1 / 62.0 ms | 1.98 s |
| 8,988.3/s | 30 s | yes | 30.8 / 757.9 / 790.3 ms | 1.93 s |
| 9,981.8/s | 30 s | no | 90.4 / 1,592.3 / 2,083.7 ms | 1.96 s |
| 7,997.4/s | 120 s | yes | 34.1 / 1,288.0 / 1,517.1 ms | 1.95 s |
| **5,998.4/s** | **150 s** | **yes** | **34.5 / 51.3 / 407.5 ms** | **1.94 s** |

- The headline is now 5,998/s at 51.3 ms p95. Scoring itself paused for 136–267 ms per snapshot, but near capacity the backlog takes seconds to clear. Ring delay stayed near the detector's 2 s interval at every rate, so Tier 2 kept up.
- **Delivery fix.** The processor could save a snapshot offset before the broker had acknowledged the scores up to it, so a crash could lose them. It now waits for every acknowledgement first and exits on a delivery failure, leaving the previous snapshot to restart from. A full local producer queue is retried. Found by reading the code; no loss was observed.
- **Cycle search budget.** `simple_cycles` had no work limit: 200 accounts with 10 counterparties each took 9.4 s. It now stops after 200,000 steps (0.07 s on the same graph) in a fixed order.
- **Seed-2 replay repeated on the new code.** Same 180/320 injected and 47/88 native attempts, the same count in every scenario, 445 ring IDs and 80.4% mostly laundering. Tier-2 delay was 1.09 s p50, 1.96 s p95, 2.48 s max. [Ring evaluation](../results/ring_eval.json)
- "Held-out" means the ring placements. Seed 1, used in development, replayed the same background period.
- The public demo was re-recorded from this replay (155 ticks, 498 alerts, 58 rings) and now carries a real drift report. The monitor flags `pair_prev` (PSI 0.752) and `u_out_uniq` (0.284) on ordinary test traffic, so those two need a different reference or threshold before an alarm on them means much.

## 2026-12-22 · Phase 10 · Reproduction and portfolio package

- `make reproduce` regenerated the README and dashboard summary and reproduced all three plots from a copy containing only tracked and staged files. The raw datasets, model bundles, snapshots and scratch logs stayed outside that copy.
- The final analysis is in [reports/writeup.md](../reports/writeup.md). The [66-second replay recording](../reports/spidr-demo.mp4) shows live playback, a transfer alert, a ring graph and the offline results. The README includes a 12-second GIF preview.
- After the seed-2 replay, Docker reported 933.4 MiB for the processor container. The clean-stop snapshot covered 1,351,711 graph edges and occupied 68.3 MiB. Those figures describe the container and serialized state, respectively. [Memory record](../results/stream_memory.json)
- Local verification passed 93 Python tests, the separate live broker integration test, Ruff lint and format, the dashboard build and lint, 9 Vitest tests and 3 headless Edge smoke tests.
- Both the Python and web jobs passed for `54e3b0d`. [GitHub Actions run](https://github.com/Pgramer1/spidr/actions/runs/50894092002)
- The successful Pages run deployed `c0361d2`. The dashboard source, replay data, results summary, and Pages workflow are identical between that commit and `54e3b0d`. The public dashboard and its JavaScript returned HTTP 200, and both public data files matched the versions in `54e3b0d`. [Pages run](https://github.com/Pgramer1/spidr/actions/runs/50892587251) · [Public dashboard](https://pgramer1.github.io/spidr/)

## 2026-12-22 · Phase 11 · Live drift

- The served XGB bundle now stores fixed histograms for the score and the ten highest-gain features, fitted on 1,015,300 HI-Small validation transfers. Existing bundles can add the reference with `python -m spidr.stream.bundle --refresh-drift-reference experiments/configs/serve_r1.yaml`. The refresh left the saved booster byte-for-byte identical.
- The processor publishes PSI, mean score, alert fraction and score-bin shares from a bounded 10,000-transfer window every five seconds. The API returns the live report at `/api/drift`, exports PSI gauges at `/metrics`, and the dashboard shows the live and validation score distributions.
- In the live benchmark, the processor scored 30,000 HI-Small test transfers followed by 90,000 LI-Small test transfers at a target 1,500/s. LI timestamps were shifted forward and LI accounts were kept disjoint, so the change includes graph cold-start effects. The last sampled HI score PSI was 0.005. The first sampled LI report, 4.67 s after the switch, flagged the score (1.052), unique outgoing accounts (1.723), 24 h outgoing count (1.198) and prior pair activity (2.235). Four fields drifted at the API check, while the monitored payment-format features stayed stable. This experiment measures detection of the replay transition. [Live drift samples](../results/drift_shift.json)

## 2026-12-22 · Phase 9 · Official score API benchmark

- The read-only score endpoint ran 1,000 warm keep-alive requests inside Compose after the API replica reached transaction 5,083,043 (1,351,711 graph edges). Round-trip p50 / p95 / p99 were 3.94 / 4.81 / 5.28 ms. Server p50 / p95 / p99 were 2.95 / 3.55 / 4.13 ms. [Benchmark record](../results/bench_score.json)
- The ring view uses Tier-1 edge scores and the topology from the detector. The GNN explanation endpoint stays deferred with GNN rescoring. Feature 10 tracks the screen recording.

## 2026-12-22 · Phase 8 · Held-out Tier-2 replay

- The detector uses bounded components of Tier-1 scores and topology. Rescoring with a format-blind TGN remains an offline experiment. It improved injected-ring recall in the matched-FPR stress test and reduced native-ring recall at the same operating point. The observed same-stream score variation and the lack of a verified incremental scorer weigh against serving it.
- A seed-2 replay planted 320 rings. The producer sent 1,021,558 transfers in 712 s, about 1,435/s, and the processor scored all of them. The detector emitted 1,391 updates across 445 distinct ring IDs. At each ID's final emission, 80.4% of rings had at least half laundering transfers, and 81.8% held at least two transfers from one attempt. Detection recall was 180/320 (56.3%) for injected attempts and 47/88 (53.4%) for native attempts. [Ring evaluation](../results/ring_eval.json)
- Among detected injected attempts, the pattern guess was correct for 59/180 (32.8%) at first detection and 106/180 (58.9%) at the last matching alert. Tier-2 wall-clock delay from triggering transfer score to ring alert was 1.04 s p50, 1.99 s p95 and 2.79 s max.

| Seed-2 scenario | Detected / planted | Median time from attempt start, stream hours |
|---|---:|---:|
| Default | 43 / 64 | 14.25 |
| Speed 6 h | 38 / 64 | 2.08 |
| Camouflage 5 | 41 / 64 | 17.77 |
| Format mix | 5 / 64 | 35.50 |
| Structuring | 53 / 64 | 15.65 |
| Native | 47 / 88 | 9.45 |

## 2026-12-22 · Phase 7 · Streaming processor benchmark

- Ran the host-to-host Kafka latency sweep against Docker Desktop with `POLARS_MAX_THREADS=1`. Each 30 s step excludes its first 5 s. Only Redpanda, Redis and the processor were running. Each mode used an isolated broker and a copy of the same warm snapshot. The single-message refinement continued after a processor restart. [Raw benchmark records](../results/bench_latency.json)

| Batch max | Highest tested rate below 100 ms p95 | p50 / p95 / p99 | First tested rate above 100 ms p95 |
|---:|---:|---:|---:|
| 256 | 9,988.4/s | 28.1 / 59.0 / 89.3 ms | 11,981.2/s at 2,479.2 ms p95 |
| 1 | 299.6/s | 47.0 / 53.6 / 56.9 ms | 349.9/s at 100.1 ms p95 |

- All scored counts matched sent counts at these steps. Batching lifted the highest passing measured rate by 33.3×. The reported endpoints bracket the measured cutoff on this machine.
- A warm processor now publishes its replay position at readiness, so the benchmark can send the first test transfer without a separate producer. The single-message processor stopped cleanly and restored at Kafka offset 23,999 and transaction 4,085,485. Offline parity over the first 25,000 broker scores, including 1,000 after the restart, had no duplicates or differences above `1e-6`. The broker integration test passed. [Parity records](../results/stream_parity.json)

## 2026-12-22 · Correction to de84ab2: compare recall at matched test FPR

Earlier entries called recall at a threshold fit for 1% or 0.1% FPR on validation “recall at 1% or 0.1% FPR.” The threshold is deployable, but the FPR it produces on test depends on the model. The new test ROC columns compare ranking at a common FPR target, with conservative handling of tied scores. Keep the validation-fit recall and its realised test FPR for operating-point decisions.

| IBM AML HI-Small, test | Seeds | R@1% test FPR | R@0.1% test FPR | Test FPR from val 1% threshold |
|---|---:|---:|---:|---:|
| XGB tabular | 5 | 0.465 ± 0.004 | 0.137 ± 0.004 | 1.03% |
| XGB + R1 | 5 | 0.705 ± 0.004 | 0.508 ± 0.003 | 1.51% |
| Edge GNN + R1 | 2 | 0.699 ± 0.003 | 0.531 ± 0.012 | 1.94% |
| TGN + R1 | 3 | 0.741 ± 0.008 | 0.513 ± 0.009 | 2.22% |
| XGB tabular, format-blind | 5 | 0.128 ± 0.003 | 0.028 ± 0.001 | 0.57% |
| XGB + R1, format-blind | 5 | 0.535 ± 0.006 | 0.424 ± 0.006 | 2.13% |
| Edge GNN + R1, format-blind | 2 | 0.538 ± 0.001 | 0.370 ± 0.002 | 4.54% |
| TGN + R1, format-blind | 3 | 0.557 ± 0.026 | 0.371 ± 0.034 | 5.52% |

- Graph features retain a large lift on both IBM variants. On HI-Small, XGB PR-AUC rises from 0.068 to 0.498 with graph features and from 0.008 to 0.321 without format. On LI-Small, matched recall at 0.1% rises from 0.056 to 0.201. On Elliptic, XGB with local and aggregated features reaches 0.698 at 0.1%, ahead of the tested GNNs. The full rerun table is in the README.
- With format, TGN + R1 leads XGB + R1 by 0.036 at matched 1% FPR, down from 0.078 at the validation-fit thresholds. At matched 0.1%, the 0.005 gap is within seed variation. Edge GNN + R1 has the highest observed mean at 0.1% with two seeds. XGB + R1 still has higher PR-AUC than either GNN.
- Format-blind TGN retains a 0.022 mean lead over XGB at matched 1%, within TGN's seed variation. At 0.1%, XGB leads by 0.053. The earlier claim that the format-blind GNNs beat XGB at both operating points does not hold. In the rerun, expected cost using each model's validation-fit cost threshold is $2.61M for blind TGN and $2.64M for blind XGB, a smaller gap than the earlier $0.21M difference.

**Ring recall at matched 0.1% FPR on original test negatives** (k=2, seed 0)

| Scenario | XGB + R1 | XGB blind | TGN + R1 | TGN blind |
|---|---:|---:|---:|---:|
| All injected (640) | 0.467 | 0.167 | 0.567 | 0.456 |
| Default (64) | 0.578 | 0.219 | 0.594 | 0.406 |
| Format mix (64) | 0.078 | 0.172 | 0.047 | 0.344 |
| Adversarial (64) | 0.156 | 0.109 | 0.391 | 0.828 |
| Native attempts (88) | 0.886 | 0.795 | 0.886 | 0.636 |

The format artifact still accounts for much of the recall on default rings. Removing the format features helps both models on format-mix rings and reduces recall on default and native attempts. Format-blind TGN beats format-blind XGB on the injected scenarios in this run, while XGB catches more native attempts. The old 78–94% range for blind TGN came from the validation-fit threshold. At the matched FPR, blind TGN ranges from 30% to 83% across injected scenarios. This single-seed stress result supports further evaluation of TGN for injected rings. Its lower native recall and the observed same-stream score variation matter for the Tier-2 decision.

## 2026-12-22 · Matched-FPR stress reruns (feature 11, offline)

- The printed stress table used a validation-only aggregation and crashed when it selected `recall_k2@test 1%`. It now uses the same scenario summary as the JSON output, including the 1% and 0.1% targets derived from original test negatives. The regression test reproduced the crash and now checks both printed columns and saved recall. The 22 targeted tests passed.
- Reran `s1_stress.yaml` and `s2_stress_format_blind.yaml` through `spidr.synth.stress` on Python 3.12.14 with the existing CUDA Torch 2.11.0+cu128 packages. The previous interpreter path was missing, so the runtime was installed under `.venv/runtime/` and used with the existing site-packages. The demo stack stayed stopped. Local logs are in `data/stress-reruns/`.
- [Standard results](../results/s1_stress.json) and [format-blind results](../results/s2_stress_format_blind.json) cover the same 640 planted and 88 native rings for both models. Both matched-FPR recall columns were verified against the per-ring detections in each scenario and scenario-pattern group. XGB fit and scoring took 44.1 s and 34.7 s, and TGN took 1,022.1 s and 973.8 s, respectively.
- XGB's validation scores were identical after injection. TGN's maximum validation score changes were 0.0483 and 0.0247, with same-stream replay differences of 0.136 and 0.294, respectively. The cross-model interpretation belongs in the matched-FPR correction entry.

## 2026-12-21 · Phase 9: serving API and React dashboard (feature 09, in progress)

**Built**
- `serve/api.py` (FastAPI). Background consumers fill bounded buffers (`serve/state.Feed`: 2,000 alerts, 500 rings, a 200k-account LRU of last scores, 20k latencies, 600 stats ticks) and a 1 s ticker publishes stats. SSE at `/api/stream` sends stats, alert and ring events; a slow client drops its oldest events and never blocks the feed.
- **Graph replica.** The API keeps its own copy of the window graph: it restores the processor's warm snapshot and folds `txns` (graph updates only, no scoring). On the finished 1.02M-transfer demo topic it caught up in under a minute. Neighbourhoods and `POST /api/score` read it; the processor's state is never shared or locked.
- `POST /api/score` is read-only (`OnlineScorer.score_readonly`). Nothing is inserted and the clock isn't advanced. Unknown accounts get ids that are in no structure. The test checks the state is unchanged and that, on the state's own clock, the features equal those of a real arrival.
- Ring "time to detection" now counts to the ring's **first** ring alert, carried across merges. The first version used the latest update, which overstates it for rings that keep growing (one ring showed 36 h).
- Dashboard (`web/`): Vite + React 19 + TypeScript strict, TanStack Query, Recharts, Cytoscape, HashRouter. Pages: Live, alert detail (TreeSHAP bars + 2-hop neighbourhood), account, rings, ring detail, monitoring, results. Graph and results pages are lazy-loaded. Types are generated: `scripts/export_types.py` → `openapi.json` → `openapi-typescript`. Response schemas mark defaulted fields as required so the generated types aren't optional.
- `LiveSource` (SSE + REST) and `ReplaySource` (plays `public/demo/session.json` on a 1 s timer, looping) sit behind one interface. `bench/record_demo.py` recorded 240 s of a 600/s demo run with 320 planted rings: 239 ticks, 240 alerts, 28 rings, 233 neighbourhoods, 0.7 MB (120 kB gzipped).
- Compose gains `api` (port 8000) and `web` (nginx, port 8080, SSE proxied unbuffered). CI gains a web job (build, lint, vitest, Playwright on the replay build), plus a Pages workflow for the replay build.

**Measured**
- **One polars thread.** Polars' default pool (16 threads) made single-row frames slow while other work loaded the machine. Inside the container, `messages_frame` for one row took 6.6 ms, and 1.3 ms with `POLARS_MAX_THREADS=1`. The read-only score went from 14.8 to 3.2 ms. Compose now sets it for every Python service. It changed the processor too: the stream's end-to-end latency at 600/s went to 8.8 ms p50 / 12.6 ms p95. Before, it was 22.7 / 34–40 ms at 200/s. Not the official bench; that reruns on an idle machine.
- `POST /api/score`, warm, keep-alive, inside the compose network, 1,000 requests, with a GPU job running: **5.9 ms p95** round trip, 4.5 ms p95 server time, against the full 1.35M-edge window. Validation only; the official run goes in `results/bench_score.json`.
- **Docker Desktop's Windows port proxy adds ~45 ms per request on a reused connection.** Same server: 4.2 ms p50 inside the network, 49 ms through `localhost` with keep-alive, 9 ms for a fresh curl connection. TCP_NODELAY on the client changes nothing. So API latency is measured inside the network, and host-side numbers on this machine shouldn't be quoted as server latency.
- Live page through nginx: stats ticks every 1.01 s (max gap 1.02 s). An alert reaches the browser stream 13 ms p50, 145 ms p95, 164 ms max after being scored (25 alerts at 600/s); the p95 is mostly the API consumer's 100 ms poll.
- Tests: 8 API tests (`TestClient`, fake feed, fixture replica), 9 vitest tests (ReplaySource, formatting), 3 Playwright smoke tests on the replay build (live feed → alert detail with graph; rings → ring graph; results).

**Open**
- Ring explanations. The ring graph is weighted by Tier-1 transfer scores for now. GNNExplainer edge importances come after the Tier-2 model decision (feature 08), which waits on the matched-FPR reruns.
- Official `/api/score` bench on an idle machine; the screen recording.
- The replay build is live at https://pgramer1.github.io/spidr/ (pushed ahead of the 07/08 commits at the user's request). Until the reruns land, its Results page shows the old summary, without the matched-FPR columns.

## 2026-12-21 · Phase 6b: robustness experiments (feature 11, offline)

`python -m spidr.eval.robustness experiments/configs/x2_robustness.yaml` (16 IBM runs + 5 format-blind XGB runs, plus Elliptic). Every model is trained once on HI-Small, thresholds are fit on HI validation, and then everything below is scored **frozen**. `--table` prints the summary. Cross-model recall comparisons in this table use each model's own validation thresholds, whose real test FPRs differ (see the correction entry above), so read across rows with the FPR columns in view. Within-row comparisons (first → last window, HI → LI, seen → held out) use one threshold and are unaffected.

**Decay within the test period (five 12 h windows, recall and real FPR at the "1%" val threshold)**

| Rung | FPR first → last | Recall first → last | PR-AUC first → last |
|---|---|---|---|
| R0 | 0.8% → 1.2% | 0.36 → 0.44 | 0.052 → 0.088 |
| R1 | 1.1% → 2.5% | 0.70 → 0.80 | 0.41 → 0.50 |
| R2 | 1.6% → 2.4% | 0.73 → 0.83 | 0.36 → 0.56 |
| R3 | 1.8% → 2.5% | 0.78 → 0.87 | 0.31 → 0.52 |
| R1 format-blind | 1.4% → 2.8% | 0.53 → 0.66 | 0.25 → 0.41 |

- No sign of decay, but the test period is too short to show any (56 h). Recall rises, and the false-positive rate rises with it. The FPR rise hits the graph models most: R1 goes from 1.1% to 2.7% in window 4.
- The last 24 h are a different stream. Volume falls from 278–320k transfers per 12 h to 97k and 63k, while laundering transfers stay at 245 and 140. The base rate roughly triples, so per-window PR-AUC isn't comparable across windows.

**Distribution shift: HI-Small → LI-Small (frozen HI models and thresholds, LI test)**

| Rung | PR-AUC HI → LI | Recall @ HI "1%" thr, HI → LI | FPR on LI | Precision HI → LI |
|---|---|---|---|---|
| R0 | 0.068 → 0.011 | | 1.08% | 4.9% → 1.4% |
| R1 | 0.498 → 0.158 | 0.757 → 0.589 | 1.46% | 5.3% → 2.2% |
| R2 | 0.474 → 0.144 | 0.783 → 0.616 | 1.99% | 4.1% → 1.7% |
| R3 | 0.386 → 0.103 | 0.834 → 0.702 | 2.39% | 3.8% → 1.7% |
| R1 format-blind | 0.321 → 0.066 | 0.627 → 0.423 | 2.09% | 3.2% → 1.1% |

- LI has half of HI's laundering rate (0.057% vs 0.113% of test transfers), so part of the PR-AUC drop is just the base rate: half the positives at the same false-alarm volume. The rest is ranking: precision falls more than 2× for every model. Recall falls less (R1 0.76 → 0.59).
- **Thresholds transfer.** On LI, R1 runs at 1.46% FPR (1.51% on HI). Refitting thresholds on LI validation changes nothing material, so the drop comes from the model's ranking, not miscalibration.
- Ordering doesn't change: R1 ≥ R2 > R3 on PR-AUC, and format-blind R1 loses the most (0.321 → 0.066, a 5× drop against R1's 3×).

**Held-out patterns (CYCLE and STACK removed from training, recall at the "1%" val threshold on test)**

| Rung | CYCLE seen → held out | STACK seen → held out |
|---|---|---|
| R0 | 0.76 → 0.77 | 0.75 → 0.75 |
| R1 | 0.93 → 0.93 | 0.93 → 0.92 |
| R2 | 0.99 → 0.99 | 0.97 → 0.95 |
| R3 | 0.99 → 0.99 | 1.00 → 0.99 |
| R1 format-blind | 0.76 → 0.78 | 0.80 → 0.78 |

- **No model needs to have seen a pattern to catch it.** Small test counts (CYCLE 65 transfers / 25 attempts, STACK 107 / 23), so differences under ~0.05 are noise.
- Even R0 catches 76% of CYCLE transfers without training on any. Format-blind R1 holds too, which rules out the format cue as the explanation. Ring-level k=2 recall at 1% for format-blind R1 is also unchanged (CYCLE 0.81 → 0.85). The graph features describe "money moving unusually through this account", not a specific shape.

**Elliptic: the dark-market shutdown (per-step test F1, val threshold)**
- Every model collapses after step 43: XGB (local) 0.84 → 0.04, XGB with all features 0.85 → 0.02, GNNs 0.5–0.7 → 0.01–0.05. LR (local + agg) falls least (0.42 → 0.15) but starts from much lower.
- This is the known result for this dataset. The illicit activity after the shutdown looks different, and nothing trained before it generalises. Graph features don't help here either.

## 2026-12-21 · Phase 6a: format-blind models (feature 11, offline)

**Setup**
- New feature-spec drop token `-format` removes the 7 `fmt_*` one-hots. Graph features never see the payment format, so `tabular+graph-format` is the whole format-blind R1 input.
- Ladder retrained on HI-Small (`x1_format_blind`), and the feature 06 stress test rerun format-blind (`s2_stress_format_blind`, same seed, so the same 640 injected rings).
- TGN and the edge GNN now freeze their input standardisation at fit time. Previously the edge GNN's `predict_graph` ignored its argument and rescored the training stream, so it couldn't score another stream. Same-stream results are unchanged (the stats come from the same train rows).

**IBM AML HI-Small, test (original → format-blind)**

| Model | Seeds | PR-AUC | R@1%FPR | R@0.1%FPR | F1 | Cost |
|---|---|---|---|---|---|---|
| XGB tabular (R0) | 5 | 0.068 → **0.008 ± 0.000** | 0.470 → 0.085 | 0.123 → 0.026 | 0.146 → 0.028 | $2.29M → $5.25M |
| XGB tabular + graph (R1) | 5 | 0.498 → **0.321 ± 0.017** | 0.757 → 0.627 | 0.561 → 0.464 | 0.543 → 0.420 | $1.53M → $2.64M |
| Edge GNN + R1 (R2) | 2 | 0.486 → 0.273 ± 0.022 | 0.780 → 0.725 | 0.580 → 0.560 | 0.519 → 0.185 | $1.47M → $2.80M |
| TGN + R1 (R3) | 3 | 0.427 → 0.277 ± 0.009 | 0.836 → **0.809** | 0.596 → **0.572** | 0.437 → 0.201 | $1.38M → **$2.43M** |
| LR tabular + graph | 1 | 0.020 → 0.008 | 0.306 → 0.114 | 0.086 → 0.040 | | $2.93M → $4.94M |

- **Almost all of the tabular signal was the format artifact.** Without it R0 is near the 0.001 base rate (PR-AUC 0.008). Its top features become amount, self-transfer and hour.
- **The graph lift is larger without the cue:** 0.008 → 0.321 PR-AUC (40×) against 0.068 → 0.498 (7.3×) with it. About two thirds of R1's PR-AUC survives without format. Top features: `pair_prev`, `self_transfer`, time since last out/in, amount.
- **Format mostly buys top-of-ranking purity.** PR-AUC and F1 fall hard for every model (F1 of the GNNs to about 0.2). Recall at the operating points falls much less, and for the GNNs hardly at all: TGN keeps 0.809 of 0.836 at 1% FPR and 0.572 of 0.596 at 0.1%.
- **Format-blind, the GNNs beat XGB at the operating points.** TGN is 0.18 ahead at 1% FPR (0.809 vs 0.627), 0.11 at 0.1%, and $0.21M cheaper. Per pattern at 1% FPR, TGN catches 97–100% of listed-attempt transfers, against 76–89% for XGB. Unlisted laundering: TGN 0.54, edge GNN 0.37, XGB 0.33.
- With format, XGB had the best PR-AUC and F1. Without it, no model wins everywhere: XGB still has the best PR-AUC (0.321) and F1 (0.420), and TGN has the best recall and cost.

**Stress test, ring recall (k=2 at 0.1% FPR, 64 rings per scenario, SE ≈ 0.06)**

| Scenario | XGB R1 | XGB format-blind | TGN + R1 | TGN format-blind |
|---|---|---|---|---|
| default (ACH) | 0.70 | 0.39 | 0.77 | 0.80 |
| speed 1h | 0.48 | 0.23 | 0.75 | 0.80 |
| camouflage 20 | 0.70 | 0.33 | 0.92 | 0.86 |
| **format mix** | **0.16** | 0.36 | **0.14** | **0.78** |
| **adversarial** | **0.19** | 0.36 | 0.44 | **0.94** |
| native attempts in test (88) | 0.92 | 0.83 | 0.94 | 0.90 |

- **Format-blind models are format-invariant by construction:** default and format-mix rings differ only in format, and their recall now matches (0.39 / 0.36 for XGB, 0.80 / 0.78 for TGN).
- **XGB pays for it.** Injected ACH rings drop from 0.70 to 0.39, so for XGB the cue was doing much of the ring detection. Native attempts barely drop (0.92 → 0.83). Native laundering accounts seem to look unusual beyond the attempt, which hijacked accounts don't.
- **TGN doesn't pay for it.** Format-blind TGN catches 78–94% of rings in *every* scenario, the format-mix and adversarial ones included (0.14 → 0.78, 0.44 → 0.94). Median time to detection at 0.1% FPR is about 0h. This is the strongest evidence yet for TGN as the Tier-2 model.
- **Caveat, TGN replay noise:** in this run the max score change between two replays of the *same* stream was 0.315 (0.05 in the original s1 run). It's a max over 5M scores and the distribution wasn't recorded, so the TGN ring numbers carry extra uncertainty beyond the binomial SE. Feature 08 should record replay-noise quantiles and repeat the ring metric over replays.
- **Caveat, format-blind isn't proxy-free.** An XGB trained to predict `ACH` from the format-blind features on normal train traffic reaches ROC-AUC 0.854 on normal val traffic (AP 0.60 at 12% ACH), mainly through `same_currency`, `self_transfer` and velocity features (scratch diagnostic, seed 0). The direct cue is gone, but ACH still correlates with behaviour. Among laundering transfers ACH is separable at 0.98 ROC-AUC, because the non-ACH laundering is almost all unlisted and behaves differently.
- Checked and ruled out: injected amounts aren't rounded to cents, but `whole_amount` and `round_100` are rare in every class (≈1%), so they can't flag injected rings.

**Decision**
- **Tier 1 stays the original XGB R1.** It is the best model on the data as given, and the format cue is legitimate for this dataset. The write-up must say that about a third of its PR-AUC rests on a simulator artifact.
- **The leading Tier-2 candidate is now format-blind TGN.** It's the most robust ring detector in every stress scenario and gives up little recall on the real test set. The final choice is still made in feature 08, on ring metrics with replay noise measured.

## 2026-12-21 · Phase 5: ring injector + stress tests (feature 06 ✅)

**Native attempt statistics (HI-Small, all periods)**
- Every listed attempt uses **ACH**: 3,208 of 3,209 transfers, the exception being one Bitcoin transfer. ACH makes up only 12% of normal traffic.
- Every attempt pays and receives in the same currency.
- 1,968 laundering transfers belong to no listed attempt, and only 65% of those are ACH.
- Median transfers per attempt ranges from 3 (RANDOM) to 14 (SCATTER-GATHER and GATHER-SCATTER). Median duration ranges from 24h (BIPARTITE) to 151h (GATHER-SCATTER).
- **The test period is only about 56h** (Sept 8 16:09 → Sept 10 23:59), so injected durations are capped there. The slowest sweep is 48h.

**Setup**
- 640 rings: 10 scenarios × 8 patterns × 8 rings. That's 35k injected transfers, camouflage included, merged into the real test period.
- Ring members are hijacked active accounts, so they keep their own normal traffic.
- The full stream was replayed through the online engine (200 s, about 25k txn/s).
- Models were trained once on the original stream (seed 0). Thresholds come from the original val scores.
- Detection means at least 1 transfer flagged (k=1), or at least min(2, ring size) flagged (k=2).
- **Checks:**
  - XGB val scores are bit-identical after injection.
  - TGN val scores move by up to 0.008. A replay of the *same* stream moves them by up to 0.05, so the shift is GPU non-determinism in scatter sums, not leakage.
  - TGN scores are therefore only reproducible to about ±0.05. That's acceptable for research but worth knowing for the demo.

**Ring recall (k=2 at 0.1% FPR, 64 rings per scenario, binomial SE ≈ 0.06)**

| Scenario | XGB R1 | TGN + R1 | XGB k=1 @1% | TGN k=1 @1% |
|---|---|---|---|---|
| default (template size and duration, ACH) | 0.70 | 0.77 | 0.94 | 1.00 |
| speed 1h | 0.48 | 0.75 | 0.98 | 1.00 |
| speed 6h | 0.64 | 0.80 | 0.97 | 1.00 |
| speed 24h | 0.73 | 0.73 | 0.98 | 1.00 |
| speed 48h | 0.69 | 0.75 | 0.98 | 1.00 |
| camouflage 5 per member | 0.75 | 0.92 | 0.97 | 1.00 |
| camouflage 20 per member | 0.70 | 0.92 | 0.94 | 1.00 |
| structuring (8–10k USD) | 0.77 | 0.72 | 1.00 | 1.00 |
| **format mix (non-ACH like normal traffic)** | **0.16** | **0.14** | **0.50** | **0.70** |
| **adversarial (48h + camouflage 20 + format mix)** | **0.19** | **0.44** | 0.56 | 0.91 |
| native attempts starting in test (88) | 0.92 | 0.94 | 0.99 | 1.00 |

- **The break point is the payment format, not speed or camouflage.**
  - Rings that pay with the normal-traffic format mix are caught about 15% of the time at 0.1% FPR, against 70–77% with ACH.
  - At 1% FPR, XGB still misses half of them.
  - The AMLworld generator gives *every* listed attempt ACH, so the models (R1 top feature: `payment_format=ACH`) learned a dataset artifact as a primary cue. That flatters every IBM AML number in this project and in the published baselines.
  - This is the most important robustness finding so far. Feature 11 gets a **format-blind** model (payment-format features removed) to measure how much of R1's lift survives without the cue.
- **Slow rings don't break detection within the window.** 24–48h rings are caught as often as 6h ones.
  - Fast 1h rings are *harder* for XGB (0.48): a ring that finishes within an hour hasn't built up its velocity and counterparty statistics yet. TGN handles them better (0.75).
  - The spec expected slow rings spread over the window to be the break point. With a 72h window and a 56h test period, that didn't happen.
- **Camouflage doesn't help the launderer.** Extra normal transfers make members *more* active, and TGN's recall rises to 0.92. Structuring just under 10k USD doesn't matter either: amounts are a minor cue next to graph behaviour.
- **TGN is more robust than XGB** on fast rings, camouflage and the adversarial combination (0.44 vs 0.19). That's the first evidence for TGN as the Tier-2 model on ring-level metrics.
- **Injected rings are harder than native ones** (0.70–0.77 vs 0.92–0.94, both ACH). There are two likely reasons:
  1. Injected rings are shorter because of the test-period cap: median durations of 14–50h against 30–142h natively.
  2. Hijacked accounts carry normal histories. Native laundering accounts in AMLworld may behave unusually beyond the attempt itself.
- **Time to detection:** for detected default and native rings the median is about 0h at 0.1% FPR, meaning the first transfer is already flagged. Format-mix and adversarial rings, when caught at all, take 17–23h. About 60–80% of rings are caught before their last transfer.
- **Pattern statistics:** injected sizes track the native templates (median transfers within ±1 for 5 of 8 patterns; STACK and SCATTER-GATHER differ because only 8 templates are sampled per scenario). Durations are shorter because of the 56h cap.

**Changes of plan**
- `synth/background.py` was dropped. Real test-period traffic is the background, and the tests build tiny streams inline.
- `prepare.prepare_ibm_frame` and `compute_graph_features` now accept any IBM-schema frame, so injected streams use exactly the same feature path as training.

## 2026-12-20 · Phase 4: temporal GNN, R3 (feature 05 ✅)

**Setup**
- TGN with a vectorised memory: a GRU memory per account, last-message aggregation, a `TransformerConv` over the 10 most recent neighbours, and causal batches of 1000 transfers.
- Memory is reset before training and carried through val into test.
- Tests prove that batch k ignores everything from batch k onward, including its own batch-mates.
- PyG's `TGNMemory` was replaced because its per-node Python loops don't scale to 515k accounts. With the vectorised memory, training takes 24 µs per edge (about 90 s per epoch) and the eval replay 13 µs per edge, at 1.5 GB.

**IBM AML HI-Small (test)**

| Model | Seeds | PR-AUC | R@1%FPR | R@0.1%FPR | F1 | Cost |
|---|---|---|---|---|---|---|
| XGB tabular + graph (R1) | 5 | **0.498 ± 0.002** | 0.757 ± 0.006 | 0.561 ± 0.007 | **0.543** | $1.53M |
| Edge GNN, tabular (R2) | 3 | 0.369 ± 0.010 | 0.714 | 0.469 | 0.440 | $1.73M |
| Edge GNN, tabular + R1 (R2) | 2 | 0.486 ± 0.006 | 0.780 | 0.580 | 0.519 | $1.47M |
| TGN, tabular | 3 | 0.374 ± 0.034 | 0.727 ± 0.050 | 0.475 ± 0.033 | 0.433 | $1.65M |
| TGN, tabular, memory 32 | 1 | 0.422 | 0.761 | 0.507 | 0.463 | $1.57M |
| **TGN, tabular + R1** | 3 | 0.427 ± 0.010 | **0.836 ± 0.001** | **0.596 ± 0.012** | 0.437 | **$1.38M** |

- **The result is mixed, not a clear win.**
  - At the operating points, TGN on R1 features beats XGBoost by well over the seed std: recall at 1% FPR goes 0.757 → 0.836 (+0.08), recall at 0.1% FPR 0.561 → 0.596, and cost $1.53M → $1.38M (−10%).
  - It is clearly worse at the very top of the ranking: PR-AUC 0.427 vs 0.498 and F1 0.437 vs 0.543. That's the high-precision region with a handful of alerts.
  - TGN catches more laundering at a realistic alert budget, while XGBoost's highest-scored alerts are purer.
- **On raw features, memory doesn't beat static message passing.** TGN tabular scores 0.374 ± 0.034 and the R2 edge GNN 0.369. Both are below XGB on hand-built features.
  - The smaller memory (32) was no worse (0.422, 1 seed, within the seed spread). The model isn't capacity-bound.
  - Seed variance is high (0.34–0.42), because the early-stopping epoch differs a lot between seeds.
- **Per pattern (test transfer recall at the val 1%-FPR threshold):**

  | Pattern (test laundering transfers) | XGB R1 | TGN tab | TGN + R1 |
  |---|---|---|---|
  | CYCLE (65) | 0.93 | 0.87 | 0.99 |
  | STACK (107) | 0.93 | 0.88 | 0.99 |
  | GATHER-SCATTER (147) | 0.97 | 0.96 | 1.00 |
  | SCATTER-GATHER (123) | 0.98 | 0.97 | 1.00 |
  | FAN-IN / FAN-OUT (71 / 74) | 0.96 / 0.98 | 0.95 / 0.99 | 1.00 / 1.00 |
  | BIPARTITE / RANDOM (52 / 45) | 0.97 / 0.95 | 0.85 / 0.98 | 1.00 / 1.00 |
  | **UNLISTED (459)** | **0.46** | 0.42 | **0.60** |

  - **Memory alone doesn't help most on CYCLE and STACK, as the spec hypothesised.** TGN-tabular is *worse* than XGB on both. With R1 features it reaches about 0.99.
  - **The biggest finding is where the misses are.** At 1% FPR, laundering inside the listed attempts is caught almost entirely (93–100%) by every graph model. The remaining misses are the 40% of laundering transfers that belong to **no listed attempt** (459 of 1,143 in test). Most of TGN's gain is there (0.46 → 0.60).
- **Ring recall saturates.** With "at least 1 flagged transfer", ring recall at 1% FPR is 99–100% for every graph model, because 1% of 1M test transfers is about 10k alerts. Feature 08 needs a stricter ring metric: a lower FPR, a minimum share of the ring flagged, and time-to-detection.
- **Inference:** the TGN replay costs about 13 µs per transfer, about 75k transfers per second on the 4060 (one run measured 5 µs on a quieter GPU). It's stateful and streaming-native, so it can follow the live stream instead of rebuilding window subgraphs the way the R2 model must (17 µs per edge).
- **Decision:**
  - Tier 1 stays XGB on online graph features. It has the best PR-AUC and F1, runs on CPU and is explainable with TreeSHAP.
  - The Tier-2 candidate is **TGN on R1 features**. It is best at the fixed-FPR headline metrics and on cost, and it's streaming-native.
  - The spec's decision rule asked for a clear margin. TGN has one on recall at 1% and 0.1% FPR, but loses on PR-AUC. So the final Tier-2 choice between TGN and the R2 edge GNN is made in feature 08, on ring-level metrics with injected rings.
- **Follow-up idea, not run:** a score ensemble of XGB and TGN. Their strengths are complementary (top-of-ranking purity vs recall at budget).

## 2026-12-20 · Phase 3: static GNNs, R2 (feature 04 ✅)

**Setup**
- torch 2.11 + cu128 and PyG 2.8 core run natively on Windows on the RTX 4060. WSL2 isn't needed.
- **Elliptic:** full-batch GraphSAGE and GAT on the undirected graph, 2 layers, hidden 128, with a jumping-knowledge readout. Unlabeled nodes take part in message passing but not in the loss. Early stopping on val PR-AUC.
- **IBM AML:** a GINe-style edge GNN (reverse message passing, edge updates), run **causally**:
  - Transfers in each 15-minute chunk are scored from embeddings built only on the preceding 72h window.
  - A test proves that perturbing later transfers leaves earlier scores unchanged.
- **Neighbour sampling was required.** The exact 2-hop neighbourhood of one chunk's endpoints had a median of 480k edges, because of hub accounts. That meant 930 ms per chunk and an out-of-memory error at 8 GB.
  - The fix: keep the 20 most recent incident edges per endpoint and 10 per 1-hop neighbour, and feed the true window degrees in as node features.
  - Result: 178 ms per chunk, about 90 s per epoch, 5.2 GB peak.

**Elliptic (test, 5 seeds)**

| Model | PR-AUC | R@1%FPR | R@0.1%FPR | F1 |
|---|---|---|---|---|
| XGB local (R0) | 0.776 ± 0.003 | 0.710 | 0.633 | 0.751 |
| MLP, no graph (local) | 0.417 ± 0.099 | 0.663 | 0.351 | 0.582 |
| GraphSAGE (local) | 0.606 ± 0.027 | 0.525 | 0.230 | 0.571 |
| GAT (local) | 0.609 ± 0.072 | 0.582 | 0.183 | 0.627 |
| GraphSAGE (local + agg) | 0.421 ± 0.066 | 0.414 | 0.113 | 0.517 |
| GAT (local + agg) | 0.362 ± 0.027 | 0.348 | 0.050 | 0.477 |
| GraphSAGE emb + XGB (local) | 0.581 ± 0.015 | 0.531 | 0.286 | 0.546 |

- **Negative result: GNNs lose clearly to XGBoost on Elliptic** (0.61 vs 0.78 PR-AUC). This matches the original Elliptic paper, where random forest on node features beat GCN.
- Message passing does help *neural* models: GraphSAGE gets 0.606 against 0.417 for an identical MLP without the graph. It just doesn't close the gap to trees.
- Neural models are unstable here. Seed std reaches 0.07–0.10, because early stopping relies on a small val set (3.5k labeled nodes, steps 30–34) with a different illicit rate (16.8% vs 6.5% in test).
- Adding the 72 aggregated features *hurts* the GNNs (0.42 / 0.36), most likely because of this overfitting and selection noise.
- **The hybrid doesn't help either.** Appending SAGE embeddings to the local features drops XGB from 0.776 to 0.581. The embeddings are fit on train labels, so XGB leans on these over-optimistic train features. Trees on R1 features (0.792) stay the best Elliptic model.

**IBM AML HI-Small (test)**

| Model | Seeds | PR-AUC | R@1%FPR | R@0.1%FPR | F1 | Cost |
|---|---|---|---|---|---|---|
| XGB tabular + graph (R1) | 5 | **0.498 ± 0.002** | 0.757 | 0.561 | **0.543** | $1.53M |
| Edge GNN, tabular edge features | 3 | 0.369 ± 0.010 | 0.714 | 0.469 | 0.440 | $1.73M |
| Edge GNN, tabular, 30-epoch budget | 1 | 0.379 | 0.694 | 0.466 | 0.447 | $2.11M |
| Edge GNN, tabular + R1 graph features | 2 | 0.486 ± 0.006 | **0.780** | **0.580** | 0.519 | **$1.47M** |

- **The GNN learns real graph signal.** From raw transfer features it goes from 0.068 (R0 XGB) to 0.369 PR-AUC. That's still below what the hand-built online features give XGB (0.498).
  - More epochs don't help: the 30-epoch run early-stopped at epoch 14 with test 0.379. So this is the capacity of the architecture under causal sampling, not under-training.
- **Given the R1 features as edge inputs, the GNN roughly ties XGB.** PR-AUC is slightly lower (0.486 vs 0.498) and F1 is lower (0.519 vs 0.543), but recall at low FPR is higher (R@0.1% 0.580 vs 0.561) and cost is lower ($1.47M vs $1.53M), from 2 seeds.
  - Message passing on top of good features adds little. The R1 ablations pointed the same way: multi-hop features were worth +0.014.
- **Cost:**
  - Training: 18–36 minutes per seed, against about 20 s for XGB.
  - Batch inference on the test set: 17 µs per edge, about 17 ms per 1k edges, in 15-minute chunks with sampling on the GPU. A 400-round XGB takes 1.8 µs per edge.
- **Decision:** XGBoost on online graph features stays the Tier-1 model. The edge GNN is a candidate for the async Tier-2 ring scorer, where tens of ms per batch is acceptable, but it has to beat the R1 model on ring recall (feature 08) to earn its place.

**Comparison with published numbers.** The AMLworld paper (Altman et al., NeurIPS 2023 D&B, arXiv 2306.16424, Table 2) reports HI-Small minority F1 of:
- GIN 28.7
- GIN+EU 47.7
- PNA 56.8
- GFP + LightGBM 62.9
- GFP + XGBoost 63.2

These figures come from the arXiv HTML and should be checked against the PDF before being quoted externally. Our results are 54.3 for XGB + online graph features and 44.0 for the edge GNN. The setups differ in ways that make our task harder:
- **Our GNN is strictly causal.** Their test graph contains *all* transactions, so message passing can use future edges.
- **We exclude the laundering-heavy tail** (Sept 10 onward, where 59% of transfers are laundering).
- **Our F1 threshold is fit on validation.** Theirs appears to be 0.5.
- **They used 4 seeds; we used 3–5.**

So the numbers aren't directly comparable. Our ranking (trees on graph features > edge GNN) agrees with theirs.

**Changes of plan**
- Dropped PNA, ego IDs and port numbering. Each epoch costs about 90 s under causal sampling, and the evidence says multi-hop structure is a small effect on this data, so the time goes to TGN and the streaming system instead.

## 2026-12-20 · Phase 2: online graph features + R1 (feature 03 ✅)

**Engine**
- `GraphState` (exact sliding-window eviction, O(1) per-account aggregates) plus `online.process`: advance, then featurize, then insert. 29 features in 7 groups.
- Verified feature by feature against a brute-force recomputation from the raw edge list, plus parity (replay = event-by-event), no-lookahead and bounded-memory tests.
- **Throughput (pure Python, single core):** 66k txn/s while the window fills, and about 28k txn/s with a full 72h window on HI-Small (≈1.45M edges in the window). The full HI-Small replay takes about 3 minutes. A 168h window holds about 3.2M edges, and LI-Small runs at about 23k txn/s.
  - That's about 0.04 ms per transfer for features, so the Tier-1 latency budget is dominated by Kafka and Redis, not by features.

**IBM AML HI-Small results (test, XGB, 5 seeds)**

| Features | PR-AUC | R@1%FPR | R@0.1%FPR | F1 | Cost |
|---|---|---|---|---|---|
| tabular (R0) | 0.068 ± 0.001 | 0.470 | 0.123 | 0.146 | $2.29M |
| graph only | 0.309 ± 0.007 | 0.593 | 0.447 | 0.383 | $3.35M |
| **tabular + graph (72h)** | **0.498 ± 0.002** | **0.757** | **0.561** | **0.543** | **$1.53M** |
| tabular + graph (24h window) | 0.422 ± 0.003 | 0.692 | 0.488 | 0.483 | $1.72M |
| tabular + graph (168h window) | 0.508 ± 0.005 | 0.736 ± 0.021 | 0.509 | 0.563 | $1.79M ± 0.17M |
| tabular + graph, no cycle | 0.493 ± 0.002 | 0.753 | 0.558 | 0.535 | $1.53M |
| tabular + 1-hop graph only | 0.484 ± 0.002 | 0.754 | 0.552 | 0.527 | $1.53M |
| LR tabular + graph | 0.020 | 0.306 | 0.086 | 0.044 | $2.93M |

- **Graph features lift PR-AUC 7.3× (0.068 → 0.498), F1 3.7× (0.146 → 0.543), and cut cost by 33% ($2.29M → $1.53M).** This is the headline R1 result.
- **LI-Small:** 0.013 → 0.145 PR-AUC (11×), R@1%FPR 0.268 → 0.569, cost $2.65M → $1.98M.
- **The two feature types are complementary.** Graph-only (0.309) and tabular-only (0.068) are each far below the combination.
- **Window:** 24h loses 0.076 PR-AUC. 168h gains only +0.010 PR-AUC but is *worse* at low FPR (R@0.1% 0.509 vs 0.561) and on cost, with higher variance, and it needs 2.2× the memory. **72h stays the default.**
- **Multi-hop structure adds a little.** Cycle features are worth +0.005 PR-AUC, and all multi-hop features together (twohop, scatter-gather, cycle) +0.014. Most of the signal is 1-hop velocity and counterparty behaviour.
- **Top features by gain:**
  - tabular + graph: ACH format 0.43, u_out_cnt_1h 0.08, pair_prev 0.07, u_out_uniq 0.05, u_out_cnt_24h 0.05, amount 0.04, cycle_len 0.03.
  - Graph-only: pair_prev 0.21, time since u's last out 0.11 and last in 0.09, u_passthrough 0.06, cycle_len 0.05.
  - Repeat pairs, burstiness and pass-through behaviour are what identify laundering.
- LR can't use the graph features well (0.020). They need non-linear interactions.

**Elliptic R1 (test, XGB, 5 seeds):** local 0.776 → + our graph (degree, PageRank, out-of-fold neighbour risk) 0.784 → + Elliptic's 72 aggregated features 0.789 → both 0.792 ± 0.002. Elliptic's signal is mostly in the node's own features, so graph information adds about +0.016.

## 2026-12-20 · Phase 1b: real data and tabular baselines (features 01 ✅, 02 ✅)

**Data figures**
- **Elliptic:** 203,769 nodes, 234,355 edges, 4,545 illicit / 42,019 licit / 157,205 unknown.
  - **0 cross-time-step edges**, which confirms that a temporal GNN has nothing to use there.
  - Illicit rate among labeled nodes: train (steps 1–29) 10.9%, val (30–34) 16.8%, test (35–49) 6.5%.
- **IBM HI-Small:** 5,078,345 transfers, 515,088 accounts, Sept 1–18 2022, 0.102% laundering (5,177).
  - 370 attempts: BIPARTITE 49, CYCLE 54, FAN-IN 40, FAN-OUT 48, GATHER-SCATTER 51, RANDOM 41, SCATTER-GATHER 44, STACK 43.
  - All 3,209 pattern rows match a transfer, but **only 62% of laundering transfers belong to a listed attempt**, so ring-level recall covers a subset of the positives.
  - 11.6% of transfers are self-transfers.
- **IBM LI-Small:** 6,924,049 transfers, 705,907 accounts, 0.051% laundering. 117 attempts, all 1,023 rows matched, and only 29% of laundering transfers are in an attempt.
- **Licenses:** Elliptic is CC BY-NC-ND 4.0, so never redistribute it; the public demo uses IBM data only. IBM AML is CDLA-Sharing 1.0.

**Finding: the AMLworld simulation tail**
- After Sept 10, normal activity stops while laundering chains finish.
  - HI-Small: Sept 11–18 has 1,108 transfers, 59% of them laundering, which is **36% of the test positives under a naive split**.
  - LI-Small: 223 transfers, 60% laundering.
- Keeping the tail would inflate every metric. `prepare.tail_start` drops the trailing days whose volume is below 1% of the median day, before the 60/20/20 split.
- Resulting test laundering rates: HI 0.113% (train 0.075%, val 0.107%), LI 0.057%.

**Other changes**
- Dropped `weekday` from the IBM features: 2.5 weeks of data make it a proxy for the simulation schedule.
- **Cost metric redesigned.** Laundered amounts are extremely heavy-tailed: 10 test transfers carry 73% of the $507M laundered.
  - Uncapped, the cost was noisy (XGB $13.3M ± 3.3M) and degenerate (on LI, the cost-optimal threshold flagged 84% of transfers).
  - The loss per missed transfer is now capped at the train p90 of laundered amounts ($18.4k on HI, $17.6k on LI). The cost is now stable.

**Results (test; XGB mean ± std over 5 seeds; LR deterministic)**

| | PR-AUC | R@1%FPR | F1 | Cost |
|---|---|---|---|---|
| Elliptic LR (local) | 0.183 | 0.032 | 0.384 | |
| Elliptic XGB (local) | 0.776 ± 0.003 | 0.710 | 0.751 | |
| Elliptic XGB (local + agg) | 0.789 ± 0.001 | 0.740 | 0.761 | |
| HI-Small LR (tabular) | 0.015 | 0.088 | 0.039 | $2.42M |
| HI-Small XGB (tabular) | 0.068 ± 0.001 | 0.470 | 0.146 | $2.29M (no model: $8.94M) |
| LI-Small XGB (tabular) | 0.013 ± 0.000 | 0.268 | 0.049 | $2.65M (no model: $4.54M) |

**Observations**
- **The Elliptic shutdown reproduces sharply.** XGB illicit F1 averages 0.84–0.86 on steps 35–42 and 0.02–0.04 on steps 43–49.
  - LR partly recovers at steps 48–49 (F1 0.25–0.5) while XGB stays near 0, which suggests XGB overfits pre-shutdown patterns. Revisit in feature 11.
- The Elliptic aggregated neighbor features add only +0.013 PR-AUC. The top local feature (`local_52`) carries 31% of the gain.
- **IBM tabular-only is weak (PR-AUC 0.068).** Payment format (ACH carries 48% of the gain) and amount do most of the work. Laundering is defined by structure, so R1 graph features have plenty of headroom.
- LR is far below XGB everywhere. It's a floor, not a contender.
- XGB on 3M rows trains in about 10 s on the 4060.

## 2026-12-20 · Phase 1a: experiment harness
- **Built:**
  - `eval/harness.py`: config → (model × feature set × seed) → `results/<name>.jsonl`.
  - `eval/report.py`: mean ± std tables written into the README and `results/summary.json`.
  - `eval/cost.py`: dollar cost, $25 per alert review, loss rate 1.0.
  - `data/prepare.py`, `models/baselines.py` (LR, XGB) and `features/tabular.py` (26 + 2×N_currency features).
- **Fix:** the val-fitted thresholds used to sit at the *next-lower* validation score, so test flagged more than validation had chosen. Thresholds now sit just below the chosen cut (`np.nextafter`), for both F1 and cost.
- **XGBoost 3.4.1 trains on CUDA on the 4060** (auto-detected).
- `results/*.jsonl` are now committed, because the results are evidence.
- **Blocked:** the datasets need a Kaggle API token.

## 2026-12-20 · Phase 0: foundation and plan
- **Plan changes vs. the original idea:**
  - IEEE-CIS is swapped for IBM AML HI-Small, which has an account graph and ring-level labels.
  - Two-tier serving.
  - Additions: a logistic regression floor, cost in dollars, robustness experiments (time decay, HI→LI prevalence shift, held-out ring pattern), PSI drift monitoring, and TreeSHAP/GNNExplainer explanations.
  - The dashboard is React (not Streamlit), with a static replay build as the public demo.
  - Neo4j, MLflow, Grafana and device/merchant nodes are dropped (reasons in ROADMAP).
- **Built:** the Elliptic and IBM AML loaders (USD normalization, pattern→transfer attachment, `txn_id` tie-break), out-of-time splits and metrics. 19 tests pass on format-faithful fixtures.
- **Environment:** uv couldn't install CPython 3.11 on Windows, so we're on 3.12.14 (PyG supports it). RTX 4060 Laptop GPU, driver 581.86. WSL2 Ubuntu 24.04 + Docker Desktop are running. Node 24.21.
