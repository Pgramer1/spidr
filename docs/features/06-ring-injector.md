# 06 · Synthetic ring injector + ring-level evaluation

**Status:** ✅ done · **Depends on:** 01, 03

## Goal
Run controlled stress tests: plant rings with known shape, size, speed and camouflage into a background stream, then measure how many get caught and how fast. IBM AML already provides real ground truth for its own attempts. The injector adds the controls that dataset can't give us.

## Scope
- Patterns: fan-in, fan-out, cycle, scatter-gather, gather-scatter, layering chain (stack), and bipartite. These match the IBM AML pattern names, so results can be compared.
- Knobs: ring size, hop count, total duration (minutes to days), amount profile (structuring just under thresholds), camouflage (normal-looking transfers mixed in by ring members), and the number of rings.
- Background: real IBM AML test-period traffic (preferred) or a simple synthetic background generator.

## Design
- `synth/injector.py`: `inject(background_df, specs, seed) -> (df, rings)`.
  - Every ring is built from a **template**: a native train-period attempt of the same pattern supplies the transfer count, duration, amount scale and currency, unless a knob overrides them.
  - Ring members are **hijacked existing accounts**: active in the test period and never in a native laundering attempt. Like real mule accounts, they keep their own normal traffic.
  - Transfers follow the money flow in stages (scatter before gather, one hop after another), are emitted in the IBM AML schema, and are merged and re-sorted with fresh `txn_id`s.
  - `rings` records each ring's `attempt_id` (≥ 1,000,000), `pattern`, `scenario`, `formation_start`, `formation_end` and knobs.
- Knobs: `n_transfers`, `duration_h`, `payment_format` (`ACH` like every native attempt, or `background` to sample from normal traffic), `camouflage` (extra normal transfers per member) and `structuring` (amounts of 8,000–9,999 USD).
- `synth/stress.py` with `experiments/configs/s1_stress.yaml`:
  - Models (R1 XGB and TGN on R1 features) are trained once on the original stream. Alert thresholds are fixed on the original validation scores at 1% and 0.1% FPR.
  - The injected stream is replayed through `features/online.py` and scored. Injection only touches the test period, and a check confirms the validation scores don't change.
  - Per ring: detected if ≥ k transfers are flagged (k = 1, or k = 2 capped at the ring size, since some native attempts have a single transfer in test), plus time-to-detection in stream hours and whether it was caught before the ring completed. The same metrics are computed for native attempts that start in the test period.
- The synthetic background generator was dropped: real test-period traffic is the background, and the unit tests build their own tiny streams.
- **Constraint:** the HI-Small test period is only about 56 hours long, so the slowest injected rings take 48 hours.

## Acceptance criteria
- [x] Injected rings follow the IBM AML pattern statistics because each ring is built from a native train-period template. The comparison is in `results/s1_stress.json` (`pattern_stats`). Durations are capped by the 56h test period.
- [x] Ring-level recall (k = 1 and 2, at 1% and 0.1% FPR) and median time-to-detection, by scenario and pattern, for R1 XGB and TGN + R1, on injected and native attempts (`results/s1_stress.json`, `results/stress_sweeps.png`).
- [x] Adversarial sweeps over speed, camouflage, structuring, payment format and a combined case. Detection breaks on **payment format** (ring recall falls from 0.70 to 0.16), not on speed or camouflage. See LOG.md.

## Tests
`tests/test_injector.py`:
- Each pattern generator produces the right topology: no self-transfers, every account used, a cycle closes through every account, fan-in has one sink, and scatter-gather gathers after it scatters.
- Injection is deterministic given the seed, and well formed: rings fall inside the period, accounts don't overlap across rings or with native laundering accounts, background rows are untouched, and the ids are re-sorted.
- On a toy stream with one planted 4-cycle and one planted fan-in, the R1 features flag both (`cycle_len = 4` on the closing hop; `v_in_uniq` counts the sink's senders), and time-to-detection is exact.
