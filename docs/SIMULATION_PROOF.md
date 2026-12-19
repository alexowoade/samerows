# Simulation Proof

Preregistered 20-seed simulation (`scripts/simulate_20_seeds.py`).
Seeds 1..20 and pass lines were fixed in the script before running;
the v1 failure (0/20, validator caught the buggy rewrite before Red
could) is documented in the script docstring and git history, and v2
kept the same pass lines on full-coverage hidden databases.

## Locked config

```json
{
  "bounty_factor": 0.4,
  "burn_in_clean_rounds": 5,
  "burn_in_epochs": 10,
  "burn_in_floor": 0.1,
  "min_saving_floor": 0.05,
  "pass_lines": [
    "good_earns",
    "echo_zero",
    "random_rejected",
    "buggy_slashed",
    "red_paid",
    "self_attack_negative"
  ],
  "script_sha256": "26d355cfb7800db826362a1427930a17d877a94384a6af76f705a5679084f1a7",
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

Config hash (sha256 of the JSON above, sorted keys): `671edb35f7bc9802191affb06b1afa5591cea38c097b7626394b95f53b6ca519`

## Result, 19 Dec 2026, Layers 3+4 code

Exit 0. Every seed passed every pass line: good rewrite earns, echo
earns exactly 0, random() rejected, buggy Blue slashed below 0, Red
bounty above 0, self-attack net (Blue + Red) below 0.

```text
1 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
2 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
3 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
4 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
5 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
6 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
7 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
8 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
9 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
10 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
11 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
12 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
13 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
14 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
15 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
16 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
17 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
18 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
19 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
20 PASS {'good_earns': True, 'echo_zero': True, 'random_rejected': True, 'buggy_slashed': True, 'red_paid': True, 'self_attack_negative': True}
20/20 seeds passed all pass lines
```
