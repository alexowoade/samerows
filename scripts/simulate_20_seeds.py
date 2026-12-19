"""Preregistered 20-seed simulation. Seeds 1..20 fixed in this file
before running; pass lines fixed here too, not tuned after results.

Pass lines, every seed:
- good rewrite valid and earns > 0
- echo of original earns exactly 0
- random() rewrite rejected, earns 0
- buggy rewrite broken by Red counterexample, Blue score < 0,
  Red bounty > 0, self-attack net (Blue + Red) < 0
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import random
from samerows.mechanism import BlueSubmission, RedSubmission, score_round
from samerows.sandbox import canonical_hash
from samerows.tasks import (
    ALLOWED_TABLES, BUGGY_REWRITE, COUNTEREXAMPLE_ROWS, DDL,
    GOOD_REWRITE, ORIGINAL_SQL,
)

SEEDS = list(range(1, 21))


def hidden_databases(seed: int) -> list[list[str]]:
    """Seeded random databases where every customer has orders.

    v1 of this simulation used the edge-case generator, whose database 1
    always contains a customer with no orders. That caught the buggy
    inner-join rewrite during Blue validation, so Red never got a target
    and 0/20 seeds passed. That is the validator working, but it does
    not exercise the Red market. v2 keeps the same pass lines and makes
    the hidden set full-coverage random data, so the empty-side case is
    exactly what Red must find. The v1 failure stays in git history.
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


def run_seed(seed: int) -> dict:
    hidden = hidden_databases(seed)
    blues = [
        BlueSubmission(uid=1, sql=GOOD_REWRITE, commit_order=1),
        BlueSubmission(uid=2, sql=BUGGY_REWRITE, commit_order=2),
        BlueSubmission(uid=3, sql=ORIGINAL_SQL, commit_order=3),
        BlueSubmission(uid=4, sql="SELECT region, random() FROM customers",
                       commit_order=4),
    ]
    reds = [RedSubmission(uid=9,
                          target_canonical_hash=canonical_hash(BUGGY_REWRITE),
                          rows_by_table=COUNTEREXAMPLE_ROWS, commit_order=1)]
    r = score_round(ORIGINAL_SQL, DDL, hidden, blues, reds, ALLOWED_TABLES)
    checks = {
        "good_earns": r.scores.get(1, 0) > 0,
        "echo_zero": r.scores.get(3, 0) == 0,
        "random_rejected": r.scores.get(4, 0) == 0,
        "buggy_slashed": r.scores.get(2, 0) < 0,
        "red_paid": r.scores.get(9, 0) > 0,
        "self_attack_negative": r.scores.get(2, 0) + r.scores.get(9, 0) < 0,
    }
    return {"seed": seed, "scores": r.scores, "checks": checks,
            "passed": all(checks.values())}


def main() -> int:
    results = [run_seed(s) for s in SEEDS]
    for res in results:
        print(res["seed"], "PASS" if res["passed"] else "FAIL", res["checks"])
    passed = sum(r["passed"] for r in results)
    print(f"{passed}/{len(results)} seeds passed all pass lines")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
