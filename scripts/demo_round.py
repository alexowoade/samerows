"""Run one full Blue/Red round locally and print the receipts.

Fresh ledger: the buggy Blue has no funded holdback bond, so Red's
nominal bounty is ESCROWED, not payable now. That is the two-coldkey
fix working, not a demo bug; an established Blue with a bond funds
the payable bounty (see live008 / judge API bond selector).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samerows.mechanism import BlueSubmission, RedSubmission, score_round
from samerows.sandbox import canonical_hash, original_work
from samerows.tasks import (
    ALLOWED_TABLES, BUGGY_REWRITE, COUNTEREXAMPLE_ROWS, DDL,
    GOOD_REWRITE, HIDDEN_DATABASES, ORIGINAL_SQL,
)


def main() -> None:
    baseline = original_work(ORIGINAL_SQL, HIDDEN_DATABASES)
    print(f"Original query logical work: {baseline}")
    blues = [
        BlueSubmission(uid=1, sql=GOOD_REWRITE, commit_order=1),
        BlueSubmission(uid=2, sql=BUGGY_REWRITE, commit_order=2),
        BlueSubmission(uid=3, sql=ORIGINAL_SQL, commit_order=3),  # echo: earns 0
        BlueSubmission(uid=4, sql="SELECT region, random() FROM customers", commit_order=4),
    ]
    reds = [
        RedSubmission(
            uid=9,
            target_canonical_hash=canonical_hash(BUGGY_REWRITE),
            rows_by_table=COUNTEREXAMPLE_ROWS,
            commit_order=1,
        )
    ]
    result = score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES, blues, reds, ALLOWED_TABLES
    )
    print(json.dumps(result.receipts, indent=2))
    print("Scores:", result.scores)
    print("Bounty payable now:", result.bounty_payable)
    print("Bounty escrowed (fresh ledger, no bond):",
          result.bounty_escrowed)
    print("Weights:", result.weights)
    good = next(r for r in result.receipts if r.get("uid") == 1)
    if good["valid"]:
        reduction = 100 * (baseline - good["logical_work"]) / baseline
        print(f"Good rewrite logical work: {good['logical_work']} "
              f"({reduction:.1f}% less than original)")
    else:
        print(f"Good rewrite rejected: {good['reason']}")


if __name__ == "__main__":
    main()
