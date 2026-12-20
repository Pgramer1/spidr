# 06 · Synthetic ring injector + ring-level evaluation

**Status:** ⬜ not started · **Depends on:** 01, 03

## Goal
Run controlled stress tests: plant rings with known shape, size, speed and camouflage into a background stream, then measure how many get caught and how fast. IBM AML already provides real ground truth for its own attempts. The injector adds the controls that dataset can't give us.

## Scope
- Patterns: fan-in, fan-out, cycle, scatter-gather, gather-scatter, layering chain (stack), and bipartite. These match the IBM AML pattern names, so results can be compared.
- Knobs: ring size, hop count, total duration (minutes to days), amount profile (structuring just under thresholds), camouflage (normal-looking transfers mixed in by ring members), and the number of rings.
- Background: real IBM AML test-period traffic (preferred) or a simple synthetic background generator.

## Design
- `synth/injector.py`: `inject(background_df, specs, seed) -> (df, rings)`. It creates fresh accounts or hijacks existing quiet ones, emits transfers in the IBM AML schema, and returns `rings` with each ring's `attempt_id`, `pattern`, `formation_start` and `formation_end`.
- `synth/background.py`: an optional generator, used for unit tests and for the latency bench.
- Evaluation:
  - `eval.metrics.ring_recall` (by pattern, with `min_flagged` k = 1 and k = 2).
  - `eval.metrics.time_to_detection` in stream time.
  - Recall vs ring speed and recall vs camouflage level curves.

## Acceptance criteria
- [ ] Injected rings follow the IBM AML pattern statistics (size and duration ranges) unless a knob overrides them. Validate against HI-Small's attempts.
- [ ] Ring-level recall and median time-to-detection, broken down by pattern, for R1 and the best GNN, on both injected and native IBM AML attempts.
- [ ] One "adversarial" sweep, such as slow rings spread over the full window length, shows where detection breaks. The write-up covers this.

## Tests
- Each pattern generator produces the right topology (a cycle closes; fan-in has one sink).
- Injection is deterministic given the seed.
- On a toy stream with one planted cycle and one planted fan-in, the R1 features flag both, and time-to-detection is computed correctly.
