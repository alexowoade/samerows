# Local Proof Log

19 Dec 2026, Muse workspace, pinned duckdb 2.0.1 / sqlglot 30.41.0.

## Demo round (scripts/demo_round.py)

- Original query logical work: 23402
- Blue uid 1 (pre-aggregation rewrite): valid, work 16000,
  provisional reward 0.3163
- Blue uid 2 (buggy inner-join rewrite): valid on hidden database,
  work 15800, provisional reward 0.3248
- Blue uid 3 (echo of original): valid, reward 0.0
- Blue uid 4 (random()): rejected, function_not_allowed: RAND
- Red uid 9: counterexample rows_differ, bounty 0.1299
- Final scores: uid1 0.3163, uid2 -0.1624, uid3 0.0, uid4 0.0, uid9 0.1299
- Weights: uid1 0.7088, uid9 0.2912
- Blue + Red self-attack net: -0.1624 + 0.1299 = -0.0325 (loses money)

## Benchmark (scripts/benchmark.py)

- correlated_subquery_to_preaggregation: 23402 -> 16000 (31.6% less)
- redundant_self_join_elimination: 410210 -> 20210 (95.1% less)
- union_all_to_single_pass: 20430 -> 20220 (1.0% less)
- Determinism check, 5 runs: logical work values [16000]

## Tests and Assay

- pytest: 8 passed
- assay run scripts/assay_adapter.py: all 7 scenarios HELD, exit 0
  (honest baseline, lazy miner, weight copying, collusion ring,
  sybil farm, stale replay, noise flood)

## Neuron layer (19 Dec 2026, later same day)

- pytest: 19 passed (8 core + 11 neurons/generator/ledger)
- Demo round and benchmark unchanged, exit 0
- Assay: all 7 scenarios HELD, exit 0
- Miner rule engine, Red counterexample endpoint, validator scoring
  service, seeded hidden-database generator, reward debt ledger and CI
  workflow added. (At that hour the chain adapter was still a stub
  with no wallet or NetUID; superseded by the testnet proof below.)

## Testnet proof (19 Dec 2026, supersedes the stub note above)

- Subnet created on Finney testnet: NetUID 746, block 8696671,
  tx 8696671-0006, activated extrinsic 8696937-0006.
- max_allowed_uids 128 (extrinsic 8696978-0006); mechanism count 2 live
  (extrinsic 8697044-0006), mechid 0 Blue, mechid 1 Red, equal split.
- Commit-reveal weights True; subnet identity on chain
  (extrinsic 8697073-0006).
- Metagraph block 8697120: 3/128 neurons, UID 0 validator, UID 1 Blue,
  UID 2 Red, miners on separate non-owner coldkeys.
- Validator weight rows committed: mechid 0 to UID 1
  (extrinsic 8697130-0006), mechid 1 to UID 2 (extrinsic 8697134-0006),
  reveal round 34969760.
- Code public at https://github.com/alexowoade/samerows commit 1f1c12c.
- Not yet: continuous rounds, EVM escrow (phase 2), checkpoint video.

## Layers 1+2 hardening (19 Dec 2026, after 1f1c12c, not yet pushed)

- pytest: 31 passed (19 prior, updated for burn-sink weights and
  coldkey-keyed debt, plus 12 new Layer 1+2 tests).
- Demo round: scores unchanged (good 0.3163, broken -0.1624,
  Red bounty 0.1299); weights now capped with burn remainder
  {1: 0.3163, 9: 0.1299, 0: 0.5538} instead of normalized to 1.
- Benchmark: 31.6% and 95.1% cuts unchanged; union_all task now
  carries its paid/open filter and honestly reports -23.4% (the
  single-pass rewrite is worse on this data; reported, not hidden).
- Lone Red break test: Red weight under 0.2 of mechid 1, burn UID
  over 0.8, Red emission at 50/50 below the Blue slash.
