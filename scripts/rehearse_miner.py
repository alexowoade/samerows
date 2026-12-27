#!/usr/bin/env python3
"""Wallet-free independent-miner rehearsal for SameRows (NetUID 746).

A guest miner runs this BEFORE registering any hotkey: no wallet, no
chain transaction, no network. It proves the guest's machine can run
the mechanism both ways:

  1. Blue rehearsal: the reference GOOD rewrite earns a positive
     score against the demo task's hidden databases.
  2. Red rehearsal: the reference counterexample breaks the buggy
     inner-join rewrite; Blue is slashed, Red earns a nominal bounty,
     and Blue + Red combined is negative (self-attack loses).
  3. Echo rehearsal: echoing the original query earns exactly 0.

Exit 0 only if all three hold. This is a rehearsal, not independent
participation: it uses operator-published reference SQL and proves
setup only. See docs/INDEPENDENT_MINER_TRIAL.md for the full trial
protocol (separate coldkey, coordinated registration, signed round,
publish notes either way).

Usage: PYTHONPATH=. python scripts/rehearse_miner.py
DuckDB pin: set SAMEROWS_PINNED_DUCKDB_VERSION to your installed
DuckDB version if it differs from the validator pin; scores are
labelled with the version actually used.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samerows.ledger import RewardDebtLedger
from samerows.mechanism import BlueSubmission, RedSubmission, score_round
from samerows.sandbox import canonical_hash
from samerows.tasks import (
    ALLOWED_TABLES, BUGGY_REWRITE, COUNTEREXAMPLE_ROWS, DDL,
    GOOD_REWRITE, HIDDEN_DATABASES, ORIGINAL_SQL,
)


def rehearse() -> dict:
    checks = {}

    blue = score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(101, GOOD_REWRITE, 1, coldkey="guest-rehearsal",
                        clean_rounds=5)],
        [], ALLOWED_TABLES, ledger=RewardDebtLedger())
    checks["blue_good_earns"] = blue.blue_scores.get(101, 0) > 0

    red = score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(102, BUGGY_REWRITE, 1, coldkey="guest-target",
                        clean_rounds=5)],
        [RedSubmission(103, canonical_hash(BUGGY_REWRITE),
                       COUNTEREXAMPLE_ROWS, 1, coldkey="guest-rehearsal")],
        ALLOWED_TABLES, ledger=RewardDebtLedger())
    checks["red_breaks_buggy"] = (
        red.blue_scores.get(102, 0) < 0 and red.red_scores.get(103, 0) > 0)
    checks["self_attack_loses"] = (
        red.blue_scores.get(102, 0) + red.red_scores.get(103, 0) < 0)

    echo = score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(104, ORIGINAL_SQL, 1, coldkey="guest-rehearsal")],
        [], ALLOWED_TABLES, ledger=RewardDebtLedger())
    checks["echo_earns_zero"] = echo.blue_scores.get(104) == 0.0

    try:
        import duckdb
        version = duckdb.__version__
    except Exception:
        version = "unknown"
    return {
        "rehearsal": "wallet-free, no chain transaction, reference SQL",
        "duckdb_version": version,
        "checks": checks,
        "scores": {
            "blue_good": blue.blue_scores.get(101),
            "buggy_blue_slashed": red.blue_scores.get(102),
            "red_nominal_bounty": red.red_scores.get(103),
            "echo": echo.blue_scores.get(104),
        },
        "status": "pass" if all(checks.values()) else "fail",
        "next_step": "docs/INDEPENDENT_MINER_TRIAL.md step 2: "
                     "coordinated registration with a separate coldkey",
    }


def main() -> int:
    report = rehearse()
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
