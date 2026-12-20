# 03 · Online graph feature engine + R1

**Status:** ✅ done · **Depends on:** 01, 02

## Goal
Build one incremental engine that keeps a bounded sliding-window multigraph and computes graph features for each incoming transfer, using only the past. It runs **offline** (replaying history to make training data) and **online** (inside the stream processor). The code is identical in both modes, so the features can't drift between training and serving.

## Scope
- IBM AML (edge level). Elliptic R1 uses the provided 72 aggregated features plus a few static graph features computed once per time step (degree, PageRank, propagated neighbor score). That part doesn't need the online engine.

## Design
- `features/graph_state.py`: `GraphState(window_s, sub_windows=(1h, 24h))`.
  - One global time-ordered edge deque per window, with **exact eviction** (`ts < now - window`). That's simpler than time buckets and exact, so amortized O(1) per edge.
  - Per-account counts and sums for the full window and each sub-window.
  - Counterparty multisets `out_cp[u][v]` / `in_cp[v][u]`, and last-seen times. Entries are deleted when they hit zero, so memory is bounded by the edges in the window.
- `features/online.py`: `process(state, ts, u, v, amount_usd)` advances the clock, calls `featurize` (which returns a tuple in `FEATURES` order) and then inserts. **The order is a hard rule: featurize first, then insert.** Features for each transfer u→v:
  - **Degree/velocity:** out-degree(u) and in-degree(v) over 1h, 24h and the full window. Transfers in the last 10 min. Time since u's last transfer.
  - **Counterparties:** unique out-counterparties(u) and unique in-counterparties(v).
  - **Flow:** sums in and out per account, the in/out ratio (pass-through accounts score near 1), and the amount relative to u's mean.
  - **2-hop:** total amount flowing into u from its in-neighbors within the window, and the number of distinct 2-hop sources of v.
  - **Cycle:** does a path v →…→ u of length ≤ 3 (and ≤ 4) exist inside the window? Found by bounded DFS with a fan-out cap.
  - **Scatter-gather:** the number of intermediaries w with u→w and w→v in the window.
  - The 29 features fall into 7 groups (`GROUPS`): velocity, flow, counterparty, pair, twohop, scatter_gather and cycle. Caps: fan-out 50, scatter-gather scan 200, cycle search 3 hops with a 500-node budget.
  - Neighbor risk from recent model scores is deferred to the streaming processor (feature 07), since it needs a model in the loop.
- `online.replay(ts, src, dst, amt, window)` streams arrays through a fresh state. `prepare.load_graph_features` caches the output at `data/features/ibm_<variant>_graph_<h>h.parquet`.
- Feature specs in configs: `tabular`, `graph`, `tabular+graph@24h`, `tabular+graph-cycle-twohop` (window suffix, then dropped groups).
- Elliptic: `features/elliptic_graph.py` adds in/out degree, PageRank, and out-of-fold neighbour risk (max/mean first-stage scores of in- and out-neighbours). Feature spec `<base>+graph`.

## Acceptance criteria
- [x] **Correctness:** all 29 features match a brute-force recomputation from the raw edge list on random streams that exercise eviction, cycles and scatter-gather.
- [x] **Parity test:** `replay()` output equals event-by-event `process()` output exactly.
- [x] **No-leakage test:** perturbing transfers from index k onward leaves the features of every earlier transfer unchanged.
- [x] **Bounded memory:** stored edges equal exactly the edges in the window. Per-account structures only hold accounts active in the window.
- [x] Elliptic neighbour risk is out-of-fold. On pure noise, its train AUC stays below 0.6, while an in-sample model reaches 0.92.
- [x] Replaying HI-Small (5.08M transfers) takes about 3 minutes: about 28k txn/s with roughly 1.45M edges in a 72h window, and 66k txn/s while the window is still filling.
- [x] R1 results rows: IBM AML R0 + graph features (HI and LI), and Elliptic R0 + aggregated features + our own features.
- [x] Ablations: window length (24h / 72h / 168h), cycle features on vs off, and 1-hop only (no twohop, scatter-gather or cycle).

## Tests
`tests/test_online_features.py` (brute-force reference, parity, leakage, memory, ordering) and `tests/test_elliptic_graph.py` (PageRank vs dense power iteration, degrees, neighbour risk, out-of-fold check).

## Risks
- Pure Python may be too slow. Profile first. Move hot loops to numpy-backed ring buffers, or use numba as a fallback.
- Hub accounts with a huge fan-out make DFS explode. The fan-out cap plus a per-call time budget handles this.
