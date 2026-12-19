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
  workflow added. Chain adapter remains an honest NotImplementedError
  stub. No wallet, no NetUID, nothing registered or submitted.
