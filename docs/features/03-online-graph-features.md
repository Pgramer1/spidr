# 03 · Online graph feature engine + R1

**Status:** ⬜ not started · **Depends on:** 01, 02

## Goal
Build one incremental engine that keeps a bounded sliding-window multigraph and computes graph features for each incoming transfer, using only the past. It runs **offline** (replaying history to make training data) and **online** (inside the stream processor). The code is identical in both modes, so the features can't drift between training and serving.

## Scope
- IBM AML (edge level). Elliptic R1 uses the provided 72 aggregated features plus a few static graph features computed once per time step (degree, PageRank, propagated neighbor score). That part doesn't need the online engine.

## Design
- `features/graph_state.py`: `GraphState(window: timedelta, bucket: timedelta)`.
  - Per-account out/in adjacency: `dict[node] -> deque[(ts, counterparty, amount_usd, txn_id)]`.
  - Time-bucketed eviction. All edges older than `now - window` are dropped when a bucket expires.
  - Running per-account aggregates (counts, sums, unique counterparties) are updated on insert and evict, so each lookup is O(1).
  - Caps: `max_fanout_for_search`, and a memory counter exposed for benchmarks.
- `features/online.py`: `featurize(txn, state) -> dict`, then `state.insert(txn)`. **The order is a hard rule: featurize first, then insert.** Features for each transfer u→v:
  - **Degree/velocity:** out-degree(u) and in-degree(v) over 1h, 24h and the full window. Transfers in the last 10 min. Time since u's last transfer.
  - **Counterparties:** unique out-counterparties(u) and unique in-counterparties(v).
  - **Flow:** sums in and out per account, the in/out ratio (pass-through accounts score near 1), and the amount relative to u's mean.
  - **2-hop:** total amount flowing into u from its in-neighbors within the window, and the number of distinct 2-hop sources of v.
  - **Cycle:** does a path v →…→ u of length ≤ 3 (and ≤ 4) exist inside the window? Found by bounded DFS with a fan-out cap.
  - **Scatter-gather:** the number of intermediaries w with u→w and w→v in the window.
  - **Neighbor risk** (optional; this only works online): the max and mean of recent model scores of u's counterparties.
- `features/build.py`: `replay(df, window) -> pl.DataFrame` streams the whole dataset through the engine and writes `data/features/<variant>_<window>.parquet`.

## Acceptance criteria
- [ ] **Parity test:** for a fixture stream, `replay()` output equals per-event `featurize()` output exactly.
- [ ] **No-leakage test:** changing or deleting any transfer at or after time t leaves all features of transfers before t unchanged.
- [ ] **Bounded memory:** with a fixed window, the number of stored edges stays bounded over a long synthetic stream.
- [ ] Replaying HI-Small (about 5M transfers) takes under 15 minutes on the dev machine. Record the throughput, since it predicts the streaming capacity.
- [ ] R1 results rows: IBM AML R0 + graph features, and Elliptic R0 + aggregated features + our own features.
- [ ] Ablations: window length (6h / 24h / 72h), and cycle features on vs off.

## Tests
`tests/test_graph_state.py` (insert/evict, aggregates match a brute-force recompute) and `tests/test_online_features.py` (parity, leakage, cycle detection on hand-built graphs).

## Risks
- Pure Python may be too slow. Profile first. Move hot loops to numpy-backed ring buffers, or use numba as a fallback.
- Hub accounts with a huge fan-out make DFS explode. The fan-out cap plus a per-call time budget handles this.
