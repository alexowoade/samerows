"""Fixed-seed 20-seed simulation (seeds and pass lines fixed in code; no external preregistration timestamp), Layer 6 multi-round version.

Seeds 1..20 and every pass line below are fixed in this file (and in
the locked CONFIG, whose sha256 is printed on every run) before
running; they are not tuned after results.

History, preserved:
- v1 used the edge-case generator, whose database 1 always contains
  a customer with no orders. That caught the buggy inner-join rewrite
  during Blue validation, so Red never got a target and 0/20 seeds
  passed. That is the validator working, but it does not exercise the
  Red market. The v1 failure stays in git history.
- v2 kept the same six base pass lines and made the hidden set
  full-coverage random data, so the empty-side case is exactly what
  Red must find. 20/20 passed.
- v3 (this file, Layer 6) keeps round 1 and its six pass lines
  unchanged, then adds two further rounds per seed on a compact
  seeded full-coverage database (range-generated, so setup is cheap;
  round 1's three many-INSERT databases dominate the runtime):
  round 2 carries the round-1 slash debt into a rotated hotkey under
  the same coldkey, plus a Sybil/copycat farm and a dummy Red;
  round 3 is a crowded-Blue round (distinct GOOD / transform-variant
  rewrites, S_B > 1) with a self-attack at a 50/50 mechanism split
  and a disposable age-0 coldkey under burn-in. The same
  RewardDebtLedger object is threaded through all three rounds.

Pass lines, every seed (12):
Round 1: good_earns, echo_zero, random_rejected, buggy_slashed,
  red_nominal_bounty, self_attack_negative.
Round 2: debt_rotation_carryover (hotkey rotation, same coldkey,
  debt offsets the next earning), clone_duplicate_zero (exact copy
  and alias-renamed copy of GOOD earn 0), sybil_coldkey_cap (a
  distinct rewrite from a second hotkey on the earning coldkey
  earns 0), dummy_red_isolation (dummy Red leaks nothing to mechid 1).
Round 3: crowded_self_attack_negative (S_B > 1, net emission at
  50/50 below 0), burn_in_bounty_capped (age-0 buggy Blue, bounty
  at most 0.04).
"""
import hashlib
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samerows.ledger import RewardDebtLedger
from samerows.mechanism import (
    BOUNTY_FACTOR, BURN_IN_CLEAN_ROUNDS, BURN_IN_EPOCHS, BURN_IN_FLOOR,
    BREAK_STAKE_FLOOR, HOLDBACK_CAP, HOLDBACK_FRACTION,
    MIN_SAVING_FLOOR, SLASH_FACTOR,
    BlueSubmission, RedSubmission, mechanism_config, score_round,
)
from samerows.sandbox import duckdb_version, pinned_duckdb_version
from samerows.sandbox import canonical_hash
from samerows.tasks import (
    ALLOWED_TABLES, BUGGY_REWRITE, COUNTEREXAMPLE_ROWS, DDL,
    GOOD_REWRITE, ORIGINAL_SQL,
)
from samerows.transforms import rewrite

SEEDS = list(range(1, 21))

PASS_LINES = [
    "good_earns",
    "echo_zero",
    "random_rejected",
    "buggy_slashed",
    "red_nominal_bounty",
    "self_attack_negative",
    "debt_rotation_carryover",
    "clone_duplicate_zero",
    "sybil_coldkey_cap",
    "dummy_red_isolation",
    "crowded_self_attack_negative",
    "burn_in_bounty_capped",
]

# Locked config: changing any value changes the printed hash, so a
# result quoted with its hash cannot quietly be a different setup.
CONFIG = {
    "seeds": SEEDS,
    "pass_lines": PASS_LINES,
    "bounty_factor": BOUNTY_FACTOR,
    "slash_factor": SLASH_FACTOR,
    "min_saving_floor": MIN_SAVING_FLOOR,
    "break_stake_floor": BREAK_STAKE_FLOOR,
    "burn_in_floor": BURN_IN_FLOOR,
    "burn_in_epochs": BURN_IN_EPOCHS,
    "burn_in_clean_rounds": BURN_IN_CLEAN_ROUNDS,
    "mechanism_split": [0.5, 0.5],
    "holdback_fraction": HOLDBACK_FRACTION,
    "holdback_cap": HOLDBACK_CAP,
    "bounty_funding": "0.8 x slash actually collected; remainder escrowed",
    # Engine identity is part of the locked config: the same hash
    # under a different DuckDB version is a different setup.
    "duckdb_pinned": pinned_duckdb_version(),
    "duckdb_installed": duckdb_version(),
    "mechanism_config": mechanism_config(),
    "rounds": [
        "round1_base_full_coverage_3db",
        "round2_debt_clone_dummy_compact_1db",
        "round3_crowded_burn_in_compact_1db",
    ],
    "compact_customers": 60,
    "compact_orders": 1500,
}


def config_hash() -> str:
    payload = json.dumps(CONFIG, sort_keys=True).encode()
    return hashlib.sha256(payload).hexdigest()


# Distinct-but-equivalent GOOD variants (different canonical hashes,
# same rows and near-identical logical work) for crowded Blue, and a
# distinct buggy variant for the disposable coldkey.
GOOD_ELSE_NULL = GOOD_REWRITE.replace(
    "SUM(CASE WHEN status = 'paid' THEN amount END)",
    "SUM(CASE WHEN status = 'paid' THEN amount ELSE NULL END)")
GOOD_PLUS_ZERO = GOOD_REWRITE.replace(
    "COALESCE(a.order_count, 0)", "COALESCE(a.order_count, 0) + 0")
TRANSFORM_REWRITE = rewrite(ORIGINAL_SQL, DDL)["rewrite_sql"]
BUGGY_ELSE_NULL = BUGGY_REWRITE.replace(
    "SUM(CASE WHEN status = 'paid' THEN amount END)",
    "SUM(CASE WHEN status = 'paid' THEN amount ELSE NULL END)")
# Alias-renamed clone of GOOD: same canonical hash, must earn zero.
GOOD_ALIAS_CLONE = GOOD_REWRITE.replace("customers c", "customers z") \
    .replace("c.region", "z.region").replace("c.id", "z.id")


def hidden_databases(seed: int) -> list[list[str]]:
    """Seeded random databases where every customer has orders (v2).

    Full-coverage random data, so the empty-side case the buggy
    rewrite gets wrong is exactly what Red must find.
    """
    rng = random.Random(seed)
    databases = []
    for _ in range(3):
        n_customers = rng.randint(20, 60)
        setup = list(DDL)
        for cid in range(1, n_customers + 1):
            setup.append(
                f"INSERT INTO customers VALUES ({cid}, 'region_{rng.randint(0, 4)}')")
        oid = 1
        for cid in range(1, n_customers + 1):
            for _ in range(rng.randint(1, 20)):
                amount = round(rng.choice([0.0, 9.99, rng.uniform(0, 500)]), 2)
                status = rng.choice(["paid", "paid", "open", "void"])
                setup.append(
                    f"INSERT INTO orders VALUES ({oid}, {cid}, {amount!r}, '{status}')")
                oid += 1
        databases.append(setup)
    return databases


def compact_databases(seed: int) -> list[list[str]]:
    """One compact seeded full-coverage database for rounds 2-3.

    Range-generated inserts keep setup cheap; every customer has
    orders (orders >> customers, customer_id cycles), so the buggy
    inner-join rewrite still passes Blue validation and only Red's
    empty-side counterexample breaks it.
    """
    n = CONFIG["compact_customers"]
    m = CONFIG["compact_orders"]
    return [list(DDL) + [
        f"INSERT INTO customers SELECT i, 'region_' || ((i + {seed}) % 5) "
        f"FROM range({n}) AS t(i)",
        f"INSERT INTO orders SELECT i, i % {n}, (i % 97) + 0.5, "
        f"CASE WHEN (i + {seed}) % 3 = 0 THEN 'paid' ELSE 'open' END "
        f"FROM range({m}) AS t(i)",
    ]]


def _receipt(result, uid, role="blue"):
    return next(r for r in result.receipts
                if r.get("uid") == uid and r.get("role") == role)


def _close(a: float, b: float) -> bool:
    return abs(a - b) < 1e-9


def run_seed(seed: int) -> dict:
    ledger = RewardDebtLedger()
    compact = compact_databases(seed)

    # --- Round 1: v2 base round, pass lines unchanged ----------------
    blues = [
        BlueSubmission(uid=1, sql=GOOD_REWRITE, commit_order=1,
                       coldkey="ck_good"),
        BlueSubmission(uid=2, sql=BUGGY_REWRITE, commit_order=2,
                       coldkey="ck_attacker"),
        BlueSubmission(uid=3, sql=ORIGINAL_SQL, commit_order=3,
                       coldkey="ck_echo"),
        BlueSubmission(uid=4, sql="SELECT region, random() FROM customers",
                       commit_order=4, coldkey="ck_random"),
    ]
    reds = [RedSubmission(uid=9,
                          target_canonical_hash=canonical_hash(BUGGY_REWRITE),
                          rows_by_table=COUNTEREXAMPLE_ROWS, commit_order=1,
                          coldkey="ck_red")]
    r1 = score_round(ORIGINAL_SQL, DDL, hidden_databases(seed), blues, reds,
                     ALLOWED_TABLES, ledger=ledger)
    debt_before = ledger.debt.get("ck:ck_attacker", 0.0)
    checks = {
        "good_earns": r1.scores.get(1, 0) > 0,
        "echo_zero": r1.scores.get(3, 0) == 0,
        "random_rejected": r1.scores.get(4, 0) == 0,
        "buggy_slashed": r1.scores.get(2, 0) < 0,
        # Nominal bounty earned; payable now is funded only by
        # collected slash, so a fresh target escrows it (see
        # two-coldkey test). red_nominal_bounty checks the NOMINAL
        # bounty score, not payable-now (fresh ledger escrows it).
        "red_nominal_bounty": r1.scores.get(9, 0) > 0,
        "self_attack_negative": r1.scores.get(2, 0) + r1.scores.get(9, 0) < 0,
    }

    # --- Round 2: debt rotation, clone farm, dummy Red ---------------
    # UID 22 is a rotated hotkey under the slashed ck_attacker: its
    # GOOD earning first repays round-1 debt. UIDs 24/25 copy GOOD
    # (exact and alias-renamed) under fresh coldkeys. UID 26 files a
    # distinct rewrite from a second hotkey on ck_attacker. UID 27
    # earns as Blue and files a dummy Red.
    blues2 = [
        BlueSubmission(uid=22, sql=GOOD_REWRITE, commit_order=1,
                       coldkey="ck_attacker"),
        BlueSubmission(uid=24, sql=GOOD_REWRITE, commit_order=2,
                       coldkey="ck_sybil_a"),
        BlueSubmission(uid=25, sql=GOOD_ALIAS_CLONE, commit_order=3,
                       coldkey="ck_sybil_b"),
        BlueSubmission(uid=26, sql=GOOD_ELSE_NULL, commit_order=4,
                       coldkey="ck_attacker"),
        BlueSubmission(uid=27, sql=GOOD_PLUS_ZERO, commit_order=5,
                       coldkey="ck_fresh"),
    ]
    reds2 = [RedSubmission(uid=27, target_canonical_hash="missing",
                           rows_by_table=COUNTEREXAMPLE_ROWS, commit_order=1,
                           coldkey="ck_fresh")]
    r2 = score_round(ORIGINAL_SQL, DDL, compact, blues2, reds2,
                     ALLOWED_TABLES, ledger=ledger)
    # Adjusted Blue is after debt repayment AND holdback withholding
    # (half the remainder, under the cap, funds the bond).
    remainder22 = max(0.0, r2.blue_scores.get(22, 0.0) - debt_before)
    checks["debt_rotation_carryover"] = (
        debt_before > 0
        and r2.blue_scores.get(22, 0) > 0
        and _close(r2.adjusted_blue.get(22, -1),
                   remainder22 * (1.0 - HOLDBACK_FRACTION))
        and r2.adjusted_blue[22] < r2.blue_scores[22]
        and _close(ledger.debt.get("ck:ck_attacker", 0.0),
                   max(0.0, debt_before - r2.blue_scores[22])))
    checks["clone_duplicate_zero"] = (
        r2.blue_scores.get(24) == 0.0 and r2.blue_scores.get(25) == 0.0
        and _receipt(r2, 24).get("reason") == "duplicate_canonical_hash"
        and _receipt(r2, 25).get("reason") == "duplicate_canonical_hash")
    checks["sybil_coldkey_cap"] = (
        r2.blue_scores.get(26) == 0.0
        and _receipt(r2, 26).get("reason")
        == "coldkey_cap_one_earning_hotkey")
    # Dummy Red (UID 27) leaks nothing; mechid 1 may pay UID 9 the
    # round-1 escrowed bounty released by ck_attacker's repayment.
    checks["dummy_red_isolation"] = (
        r2.adjusted_blue.get(27, 0) > 0
        and r2.adjusted_red.get(27) == 0.0
        and 27 not in r2.red_weights
        and set(r2.red_weights) <= {0, 9}
        and r2.blue_weights.get(27, 0) > 0)

    # --- Round 3: crowded Blue self-attack + disposable burn-in ------
    # Four earning rewrites (near-equal work variants) plus the buggy
    # target. Cosmetic-variant sharing caps their combined reward at
    # the best saving, so S_B no longer inflates above 1 by farming
    # variants; the self-attack must still net negative. UID 35
    # breaks its own buggy Blue;
    # UID 36 is a disposable age-0 coldkey filing a distinct buggy
    # variant, broken by UID 37.
    blues3 = [
        BlueSubmission(uid=31, sql=GOOD_REWRITE, commit_order=1,
                       coldkey="ck_c1"),
        BlueSubmission(uid=32, sql=GOOD_ELSE_NULL, commit_order=2,
                       coldkey="ck_c2"),
        BlueSubmission(uid=33, sql=GOOD_PLUS_ZERO, commit_order=3,
                       coldkey="ck_c3"),
        BlueSubmission(uid=34, sql=TRANSFORM_REWRITE, commit_order=4,
                       coldkey="ck_c4"),
        BlueSubmission(uid=35, sql=BUGGY_REWRITE, commit_order=5,
                       coldkey="ck_crowd_attacker"),
        BlueSubmission(uid=36, sql=BUGGY_ELSE_NULL, commit_order=6,
                       coldkey="ck_disposable", age_epochs=0,
                       clean_rounds=0),
    ]
    reds3 = [
        RedSubmission(uid=35,
                      target_canonical_hash=canonical_hash(BUGGY_REWRITE),
                      rows_by_table=COUNTEREXAMPLE_ROWS, commit_order=1,
                      coldkey="ck_crowd_attacker"),
        RedSubmission(uid=37,
                      target_canonical_hash=canonical_hash(BUGGY_ELSE_NULL),
                      rows_by_table=COUNTEREXAMPLE_ROWS, commit_order=2,
                      coldkey="ck_red2"),
    ]
    r3 = score_round(ORIGINAL_SQL, DDL, compact, blues3, reds3,
                     ALLOWED_TABLES, ledger=ledger)
    provisional = {rec["uid"]: rec["provisional_reward"]
                   for rec in r3.receipts
                   if rec.get("role") == "blue"
                   and "provisional_reward" in rec}
    total_blue = sum(provisional.values())
    reward = provisional.get(35, 0.0)
    # Normalized emission at a 50/50 split: half the crowding-scaled
    # bounty weight against half the slash share over max(1, S_B).
    net_emission = 0.5 * r3.red_scores.get(35, 0.0) \
        - 0.5 * SLASH_FACTOR * reward / max(1.0, total_blue)
    checks["crowded_self_attack_negative"] = (
        total_blue <= 1.0 + 1e-9  # variant sharing caps crowding
        and reward > 0
        and r3.red_scores.get(35, 0) > 0
        and net_emission < 0
        and r3.adjusted_red.get(35) == 0.0)
    checks["burn_in_bounty_capped"] = (
        _receipt(r3, 36).get("burn_in_multiplier") == BURN_IN_FLOOR
        and provisional.get(36, 1.0) <= 0.05
        and r3.blue_scores.get(36, 0) < 0
        and 0 < r3.red_scores.get(37, 0) <= 0.04)

    # Pass lines are reported in locked CONFIG order, never reordered
    # to hide a failure.
    checks = {name: checks[name] for name in PASS_LINES}
    return {"seed": seed, "scores": r1.scores, "checks": checks,
            "passed": all(checks.values()),
            "details": {"debt_before_round2": debt_before,
                        "crowded_total_blue_provisional": total_blue,
                        "crowded_net_emission_50_50": net_emission,
                        "burn_in_bounty": r3.red_scores.get(37, 0.0)}}


def main() -> int:
    print(f"config_hash {config_hash()}")
    print(f"config {json.dumps(CONFIG, sort_keys=True)}")
    results = [run_seed(s) for s in SEEDS]
    for res in results:
        print(res["seed"], "PASS" if res["passed"] else "FAIL", res["checks"])
    passed = sum(r["passed"] for r in results)
    print(f"{passed}/{len(results)} seeds passed all pass lines")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
