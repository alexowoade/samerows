# Simulation Proof

Fixed-seed 20-seed simulation (seeds and pass lines fixed in code; no external preregistration timestamp) (`scripts/simulate_20_seeds.py`).
Seeds 1..20 and all pass lines are fixed in the script and in its
locked `CONFIG` dict; the script prints the sha256 of that config
(sorted-keys JSON) on every run, so a quoted result cannot quietly
be a different setup.

History: v1 used the edge-case generator, whose database 1 always
contains a customer with no orders; the validator caught the buggy
inner-join rewrite before Red could, so 0/20 seeds passed (the
validator working, but the Red market unexercised; the v1 failure
stays in git history). v2 kept the same six base pass lines on
full-coverage hidden databases and passed 20/20. v3 (Layer 6, this
run) keeps round 1 and its six pass lines unchanged, then adds two
further rounds per seed, threading one `RewardDebtLedger` through
all three rounds. Rounds 2-3 use one compact seeded full-coverage
database (60 customers, 1500 orders, range-generated inserts)
because round 1's three many-INSERT databases dominate the runtime;
every customer still has orders, so the buggy rewrite still passes
Blue validation and only Red's empty-side counterexample breaks it.

## Locked config

```json
{
  "bounty_factor": 0.4,
  "burn_in_clean_rounds": 5,
  "burn_in_epochs": 10,
  "burn_in_floor": 0.1,
  "compact_customers": 60,
  "compact_orders": 1500,
  "mechanism_split": [
    0.5,
    0.5
  ],
  "min_saving_floor": 0.05,
  "pass_lines": [
    "good_earns",
    "echo_zero",
    "random_rejected",
    "buggy_slashed",
    "red_paid",
    "self_attack_negative",
    "debt_rotation_carryover",
    "clone_duplicate_zero",
    "sybil_coldkey_cap",
    "dummy_red_isolation",
    "crowded_self_attack_negative",
    "burn_in_bounty_capped"
  ],
  "rounds": [
    "round1_base_full_coverage_3db",
    "round2_debt_clone_dummy_compact_1db",
    "round3_crowded_burn_in_compact_1db"
  ],
  "seeds": [
    1,
    2,
    3,
    4,
    5,
    6,
    7,
    8,
    9,
    10,
    11,
    12,
    13,
    14,
    15,
    16,
    17,
    18,
    19,
    20
  ],
  "slash_factor": 0.5
}
```

Config hash (sha256 of the config JSON above, sorted keys):
`3a48d7c86da7c9aa942301f3fd6ef2e8b30ec7b03bbf6f6e6f29b614da324c8e`

## Multi-round checks

| Round | Pass line | What must hold, every seed |
|---|---|---|
| 1 (base, 3 hidden DBs) | `good_earns` | GOOD rewrite valid and earns > 0 |
| 1 | `echo_zero` | Echo of the original earns exactly 0 |
| 1 | `random_rejected` | `random()` rewrite rejected, earns 0 |
| 1 | `buggy_slashed` | Buggy Blue broken by Red, Blue score < 0 |
| 1 | `red_paid` | Red bounty > 0 |
| 1 | `self_attack_negative` | Blue + Red net < 0 |
| 2 (compact DB) | `debt_rotation_carryover` | Round-1 slash debt on the attacker's coldkey offsets a rotated hotkey's (new UID, same coldkey) GOOD earning by exactly the debt; hotkey rotation does not whitewash debt |
| 2 | `clone_duplicate_zero` | Exact copy and alias-renamed copy of GOOD both earn 0 (`duplicate_canonical_hash`) |
| 2 | `sybil_coldkey_cap` | A distinct rewrite from a second hotkey on the earning coldkey earns 0 (`coldkey_cap_one_earning_hotkey`): the Sybil/copycat farm gets one earner per coldkey |
| 2 | `dummy_red_isolation` | An earning Blue filing a dummy Red leaks nothing to mechid 1: adjusted Red 0, Red weights `{0: 1.0}` (all burn) |
| 3 (compact DB) | `crowded_self_attack_negative` | Four distinct GOOD / transform-variant rewrites plus the buggy target push total Blue provisional S_B > 1; the self-attacker's net emission at a 50/50 mechanism split (half the crowding-scaled bounty `0.4R/max(1,S_B)` against half the slash share `0.5R/max(1,S_B)`) is < 0, and its adjusted Red is 0 because the bounty only repays slash debt |
| 3 | `burn_in_bounty_capped` | Disposable age-0 coldkey filing a distinct buggy variant: burn-in multiplier 0.1, provisional <= 0.05, slashed, and the Red bounty against it is > 0 but <= 0.04 |

## Result, 19 Dec 2026, Layer 6 code

Exit 0, 20/20 seeds passed all 12 pass lines. Real output:

```text
config_hash 3a48d7c86da7c9aa942301f3fd6ef2e8b30ec7b03bbf6f6e6f29b614da324c8e
config {"bounty_factor": 0.4, "burn_in_clean_rounds": 5, "burn_in_epochs": 10, "burn_in_floor": 0.1, "compact_customers": 60, "compact_orders": 1500, "mechanism_split": [0.5, 0.5], "min_saving_floor": 0.05, "pass_lines": ["good_earns", "echo_zero", "random_rejected", "buggy_slashed", "red_paid", "self_attack_negative", "debt_rotation_carryover", "clone_duplicate_zero", "sybil_coldkey_cap", "dummy_red_isolation", "crowded_self_attack_negative", "burn_in_bounty_capped"], "rounds": ["round1_base_full_coverage_3db", "round2_debt_clone_dummy_compact_1db", "round3_crowded_burn_in_compact_1db"], "seeds": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20], "slash_factor": 0.5}
1 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
2 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
3 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
4 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
5 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
6 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
7 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
8 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
9 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
10 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
11 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
12 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
13 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
14 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
15 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
16 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
17 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
18 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
19 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
20 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
20/20 seeds passed all pass lines
```


## Rerun, 25 Dec 2026, funded bounty + break-stake floor

DuckDB 2.0.1 pinned. Config now includes holdback bond, bounty
payable capped at 0.8 x slash actually collected, and break stake
floor 0.05. Exit 0, 20/20 seeds passed all 12 pass lines.

```text
config_hash b6e828b6119e1b77d9c5d9a525aa0b53dc4c89a1368c7ab742ac458cd416b708
config {"bounty_factor": 0.4, "bounty_funding": "0.8 x slash actually collected; remainder escrowed", "break_stake_floor": 0.05, "burn_in_clean_rounds": 5, "burn_in_epochs": 10, "burn_in_floor": 0.1, "compact_customers": 60, "compact_orders": 1500, "duckdb_installed": "2.0.1", "duckdb_pinned": "2.0.1", "holdback_cap": 0.5, "holdback_fraction": 0.5, "mechanism_config": {"bounty_factor": 0.4, "bounty_per_collected_slash": 0.8, "break_stake_floor": 0.05, "burn_in_clean_rounds": 5, "burn_in_epochs": 10, "burn_in_floor": 0.1, "duckdb_installed": "2.0.1", "duckdb_pinned": "2.0.1", "holdback_cap": 0.5, "holdback_fraction": 0.5, "min_saving_floor": 0.05, "slash_factor": 0.5, "sqlglot_version": "30.41.0"}, "mechanism_split": [0.5, 0.5], "min_saving_floor": 0.05, "pass_lines": ["good_earns", "echo_zero", "random_rejected", "buggy_slashed", "red_paid", "self_attack_negative", "debt_rotation_carryover", "clone_duplicate_zero", "sybil_coldkey_cap", "dummy_red_isolation", "crowded_self_attack_negative", "burn_in_bounty_capped"], "rounds": ["round1_base_full_coverage_3db", "round2_debt_clone_dummy_compact_1db", "round3_crowded_burn_in_compact_1db"], "seeds": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20], "slash_factor": 0.5}
1 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
2 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
3 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
4 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
5 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
6 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
7 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
8 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
9 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
10 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
11 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
12 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
13 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
14 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
15 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
16 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
17 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
18 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
19 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
20 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
20/20 seeds passed all pass lines
```

## Rerun 27 Dec 2026 (Opus audit fixes)

Cosmetic-variant sharing caps crowded provisional; pass line
`red_paid` renamed `red_nominal_bounty` (nominal, not payable).

```text
config_hash 07cd24015e3fc61a894258af862880e38575e1469c50203a737b4313550890c9
config {"bounty_factor": 0.4, "bounty_funding": "0.8 x slash actually collected; remainder escrowed", "break_stake_floor": 0.05, "burn_in_clean_rounds": 5, "burn_in_epochs": 10, "burn_in_floor": 0.1, "compact_customers": 60, "compact_orders": 1500, "duckdb_installed": "2.0.1", "duckdb_pinned": "2.0.1", "holdback_cap": 0.5, "holdback_fraction": 0.5, "mechanism_config": {"bounty_factor": 0.4, "bounty_per_collected_slash": 0.8, "break_stake_floor": 0.05, "burn_in_clean_rounds": 5, "burn_in_epochs": 10, "burn_in_floor": 0.1, "duckdb_installed": "2.0.1", "duckdb_pinned": "2.0.1", "holdback_cap": 0.5, "holdback_fraction": 0.5, "holdback_release_fraction": 0.25, "min_saving_floor": 0.05, "near_equal_work_band": 0.02, "slash_factor": 0.5, "sqlglot_version": "30.41.0"}, "mechanism_split": [0.5, 0.5], "min_saving_floor": 0.05, "pass_lines": ["good_earns", "echo_zero", "random_rejected", "buggy_slashed", "red_nominal_bounty", "self_attack_negative", "debt_rotation_carryover", "clone_duplicate_zero", "sybil_coldkey_cap", "dummy_red_isolation", "crowded_self_attack_negative", "burn_in_bounty_capped"], "rounds": ["round1_base_full_coverage_3db", "round2_debt_clone_dummy_compact_1db", "round3_crowded_burn_in_compact_1db"], "seeds": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20], "slash_factor": 0.5}
1 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
2 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
3 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
4 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
5 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
6 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
7 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
8 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
9 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
10 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
11 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
12 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
13 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
14 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
15 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
16 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
17 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
18 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
19 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
20 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_nominal_bounty': True, 'self_attack_negative': True, 'debt_rotation_carryover': True, 'clone_duplicate_zero': True, 'sybil_coldkey_cap': True, 'dummy_red_isolation': True, 'crowded_self_attack_negative': True, 'burn_in_bounty_capped': True}
20/20 seeds passed all pass lines
```
