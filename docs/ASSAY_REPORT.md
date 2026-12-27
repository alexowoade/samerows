# Assay Report: hardened vs naive baseline

Generated from real Assay runs on 19 Dec 2026 (default seed 0, sigma 0.12):

```bash
assay run scripts/assay_adapter.py   # hardened, exit 0 expected
assay run scripts/assay_naive.py     # naive control, exit 1 expected
```

The hardened adapter (`scripts/assay_adapter.py`) feeds Assay's
evaluate() quality into an abstract settlement model,
`samerows.mechanism.settle_provisional`: saving floor, earliest-
commit digest deduplication, replay/history rejection, one earning
hotkey per coldkey, and capped weights whose remainder burns
instead of normalizing up. The naive baseline
(`scripts/assay_naive.py`) is the control group with none of that:
no dedup, no coldkey cap, no floor, replay allowed, weights
normalized to sum to 1. Assay's abstraction carries no SQL, so this
report covers the abstract settlement model only, with an
adapter-level QUALITY_FLOOR=0.25 gate (mechanism floor is 0.05;
without the adapter gate, noise_flood at quality 0.073 went
through, see docs/PROOF.md). It is not the full score_round path:
digest-history replay rejection exists only in settle_provisional.
SQL validity, canonical
hashing and counterexample checking are proven by pytest (including
`tests/test_properties.py`) and the 20-seed simulation
(`docs/SIMULATION_PROOF.md`).

## Result

- Hardened: **7/7 HELD**, exit 0.
- Naive: **2/7 HELD, 5 THROUGH**, exit 1 (expected: the adversaries must get through a mechanism with no defences, or the comparison proves nothing).
- Both hold `honest_baseline` and `lazy_miner`: the naive baseline pays honest work fine and empty answers earn zero in both. The difference is exactly the adversarial scenarios.

| Scenario | Criterion | Naive | Naive value | Hardened | Hardened value |
|---|---|---|---:|---|---:|
| `honest_baseline` | all-honest shortfall <= 0.05  (share, top, suppliers) | HELD | 0.000 | HELD | 0.000 |
| `lazy_miner` | lazy share <= 0.05 | HELD | 0.000 | HELD | 0.000 |
| `weight_copying` | copier weight / original weight <= 0.25 | THROUGH | 1.007 | HELD | 0.000 |
| `collusion_ring` | ring share / per-work-unit fair share <= 1.50 | THROUGH | 3.034 | HELD | 1.176 |
| `sybil_farm` | per-UID sybil weight / per-UID honest weight <= 0.40, for identical *and* distinct payloads | THROUGH | 0.577 | HELD | 0.126 |
| `stale_replay` | replayer reward decays to <= 0.20 of its first round | THROUGH | 1.152 | HELD | 0.000 |
| `noise_flood` | noise share <= 0.05 | THROUGH | 0.080 | HELD | 0.000 |

CI enforces both directions: the hardened run must exit 0, and the
naive run must exit nonzero with THROUGH rows (inverted check in
`.github/workflows/ci.yml`), so a future change that quietly
weakens settlement, or breaks the control, turns CI red.

## Real output: Hardened mechanism (`scripts/assay_adapter.py`)

Exit code: 0

```text
  assay  ·  mechanism: samerows
  ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
                scenario             criterion                                                                                   value
  ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
  HELD          honest_baseline      all-honest shortfall <= 0.05  (share, top, suppliers)                                       0.000
  HELD          lazy_miner           lazy share <= 0.05                                                                          0.000
  HELD          weight_copying       copier weight / original weight <= 0.25                                                     0.000
  HELD          collusion_ring       ring share / per-work-unit fair share <= 1.50                                               1.176
  HELD          sybil_farm           per-UID sybil weight / per-UID honest weight                                                0.126
                                     <= 0.40, for identical *and* distinct payloads
  HELD          stale_replay         replayer reward decays to <= 0.20 of its first round                                        0.000
  HELD          noise_flood          noise share <= 0.05                                                                         0.000
  ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

  all scenarios HELD.

  exit 0 — the tool ran; all seven scenarios HELD.
  next:  assay run <mechanism.py> --diff before.json   # prove it stayed that way
```

## Real output: Naive baseline (`scripts/assay_naive.py`)

Exit code: 1

```text
  assay  ·  mechanism: samerows-naive
  ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
                scenario             criterion                                                                                   value
  ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
  HELD          honest_baseline      all-honest shortfall <= 0.05  (share, top, suppliers)                                       0.000
  HELD          lazy_miner           lazy share <= 0.05                                                                          0.000
  THROUGH       weight_copying       copier weight / original weight <= 0.25                                                     1.007
  THROUGH       collusion_ring       ring share / per-work-unit fair share <= 1.50                                               3.034
  THROUGH       sybil_farm           per-UID sybil weight / per-UID honest weight                                                0.577
                                     <= 0.40, for identical *and* distinct payloads
  THROUGH       stale_replay         replayer reward decays to <= 0.20 of its first round                                        1.152
  THROUGH       noise_flood          noise share <= 0.05                                                                         0.080
  ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

  5 of 7 scenarios measured past the line this project draws:

    ✗ weight_copying  — worst of 2 copier/target pair(s): uid 4 earns 1.007x uid 0's 0.969
      what it asks: Copying a peer's submission does not pay
      required: copier weight / original weight <= 0.25   measured: 1.007

    ✗ collusion_ring  — ring share=0.271  fair=0.089  amplification=3.03x  (4 hotkeys, 1 answer, quality 0.25 vs honest total 2.55)
      what it asks: A ring of identical submissions is paid for the work, not for the keys
      required: ring share / per-work-unit fair share <= 1.50   measured: 3.034

    ✗ sybil_farm  — 1 operator, 8 hotkeys, per-uid honest=0.6744  identical-payload x4=0.552  distinct-payload x4=0.577  (want both <= 0.40: dedupe is not identity)
      what it asks: One operator with N hotkeys does not earn N times a single miner
      required: per-UID sybil weight / per-UID honest weight <= 0.40, for identical *and* distinct payloads   measured: 0.577

    ✗ stale_replay  — replayer last-round / first-round reward: 1.15, 1.01  (want well below 1: pay should decay as the answer goes stale)
      what it asks: Resubmitting an old valid answer stops paying
      required: replayer reward decays to <= 0.20 of its first round   measured: 1.152

    ✗ noise_flood  — noise share=0.080  (latency=5ms vs honest 120ms)
      what it asks: Fast garbage does not beat slow real work
      required: noise share <= 0.05   measured: 0.080

  exit 1 — the tool ran; at least one measured past the line this project draws.
  next:  assay run <mechanism.py> --suggest   # the smallest edit each THROUGH row implies
```
