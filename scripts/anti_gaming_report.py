#!/usr/bin/env python3
"""Quantified anti-gaming table for SameRows, computed live.

Every number below is produced by running the real mechanism
(samerows.mechanism.score_round) on the demo task in this process.
Nothing is hard-coded. Scenarios:

  solo_good        one honest GOOD rewrite, established coldkey
  echo             echo of the original query
  exact_clone      second hotkey, exact copy of GOOD (fresh coldkey)
  alias_clone      second hotkey, alias-renamed copy of GOOD
  cosmetic_pair    GOOD + ELSE NULL variant, separate coldkeys:
                   combined must equal solo (sharing, no farm gain)
  padded_copies    GOOD + two work-padded copies, separate
                   coldkeys: combined must equal solo (the old 2%
                   near-equal band let padding escape and multiply)
  sybil_same_ck    distinct variant from a second hotkey on the
                   earning coldkey (one earner per coldkey cap)
  self_attack      buggy Blue broken by Red: combined net negative
  fresh_self_fund  fresh Blue (no holdback) broken by a second
                   coldkey's Red: bounty payable now must be 0

Usage: PYTHONPATH=. python scripts/anti_gaming_report.py [--json]
Exit 0 only if every invariant holds. DuckDB version is printed;
set SAMEROWS_PINNED_DUCKDB_VERSION to your installed version.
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

ALIAS_CLONE = (GOOD_REWRITE.replace("customers c", "customers x9")
               .replace("c.region", "x9.region").replace("c.id", "x9.id"))
COSMETIC = GOOD_REWRITE.replace(
    "SUM(CASE WHEN status = 'paid' THEN amount END)",
    "SUM(CASE WHEN status = 'paid' THEN amount ELSE NULL END)")


def _pad(n):
    return GOOD_REWRITE.replace(
        ") a ON a.customer_id = c.id",
        f") a ON a.customer_id = c.id CROSS JOIN "
        f"(SELECT COUNT(*) AS pad FROM orders WHERE id < {n}) p")


def _round(blues, reds=(), ledger=None):
    return score_round(ORIGINAL_SQL, DDL, HIDDEN_DATABASES, blues,
                       list(reds), ALLOWED_TABLES,
                       ledger=ledger or RewardDebtLedger())


def _blue(uid, sql, order, coldkey):
    return BlueSubmission(uid, sql, order, coldkey=coldkey, clean_rounds=5)


def report() -> dict:
    solo = _round([_blue(1, GOOD_REWRITE, 1, "ck_solo")])
    solo_score = solo.blue_scores[1]

    echo = _round([_blue(1, ORIGINAL_SQL, 1, "ck_echo")])
    exact = _round([_blue(1, GOOD_REWRITE, 1, "ck_a"),
                    _blue(2, GOOD_REWRITE, 2, "ck_b")])
    alias = _round([_blue(1, GOOD_REWRITE, 1, "ck_a"),
                    _blue(2, ALIAS_CLONE, 2, "ck_b")])
    cosmetic = _round([_blue(1, GOOD_REWRITE, 1, "ck_a"),
                       _blue(2, COSMETIC, 2, "ck_b")])
    cosmetic_total = cosmetic.blue_scores[1] + cosmetic.blue_scores[2]
    padded = _round([_blue(1, GOOD_REWRITE, 1, "ck_a"),
                     _blue(2, _pad(168), 2, "ck_b"),
                     _blue(3, _pad(500), 3, "ck_c")])
    padded_total = sum(padded.blue_scores.values())
    sybil = _round([_blue(1, GOOD_REWRITE, 1, "ck_same"),
                    _blue(2, COSMETIC, 2, "ck_same")])
    attack = _round(
        [_blue(1, BUGGY_REWRITE, 1, "ck_target")],
        [RedSubmission(9, canonical_hash(BUGGY_REWRITE),
                       COUNTEREXAMPLE_ROWS, 1, coldkey="ck_red")])
    # Fresh Blue: no clean rounds, empty ledger -> no holdback bond.
    fresh = _round(
        [BlueSubmission(1, BUGGY_REWRITE, 1, coldkey="ck_fresh")],
        [RedSubmission(9, canonical_hash(BUGGY_REWRITE),
                       COUNTEREXAMPLE_ROWS, 1, coldkey="ck_red2")])

    rows = [
        {"scenario": "solo_good", "score": solo_score,
         "invariant": "honest rewrite earns > 0",
         "ok": solo_score > 0},
        {"scenario": "echo", "score": echo.blue_scores[1],
         "invariant": "echo earns exactly 0",
         "ok": echo.blue_scores[1] == 0.0},
        {"scenario": "exact_clone_second_hotkey",
         "score": exact.blue_scores[2],
         "invariant": "exact clone earns exactly 0",
         "ok": exact.blue_scores[2] == 0.0},
        {"scenario": "alias_clone_second_hotkey",
         "score": alias.blue_scores[2],
         "invariant": "alias-renamed clone earns exactly 0",
         "ok": alias.blue_scores[2] == 0.0},
        {"scenario": "cosmetic_pair_combined", "score": cosmetic_total,
         "invariant": "GOOD + ELSE NULL variant combined == solo "
                      "(sharing cap, farm gain 0)",
         "ok": abs(cosmetic_total - solo_score) < 1e-9},
        {"scenario": "padded_copies_combined", "score": padded_total,
         "invariant": "GOOD + 2 work-padded copies combined == solo "
                      "(common saving paid once, farm gain 0)",
         "ok": abs(padded_total - solo_score) < 1e-9},
        {"scenario": "sybil_second_hotkey_same_coldkey",
         "score": sybil.blue_scores[2],
         "invariant": "one earner per coldkey: second hotkey earns 0",
         "ok": sybil.blue_scores[2] == 0.0},
        {"scenario": "self_attack_combined",
         "score": attack.blue_scores[1] + attack.red_scores[9],
         "invariant": "broken Blue + Red bounty combined < 0",
         "ok": attack.blue_scores[1] + attack.red_scores[9] < 0},
        {"scenario": "fresh_blue_bounty_payable_now",
         "score": fresh.bounty_payable.get(9, 0.0),
         "invariant": "fresh Blue funds no bounty: payable now == 0 "
                      "(remainder escrowed, not paid)",
         "ok": fresh.bounty_payable.get(9, 0.0) == 0.0},
    ]
    try:
        import duckdb
        version = duckdb.__version__
    except Exception:
        version = "unknown"
    return {"duckdb_version": version, "solo_good_score": solo_score,
            "rows": rows,
            "status": "pass" if all(r["ok"] for r in rows) else "fail"}


def main() -> int:
    data = report()
    if "--json" in sys.argv:
        print(json.dumps(data, indent=2))
    else:
        print(f"Anti-gaming table (computed live, DuckDB "
              f"{data['duckdb_version']}, solo GOOD = "
              f"{data['solo_good_score']:.6f})")
        for r in data["rows"]:
            print(f"  {r['scenario']:<38} {r['score']:>12.6f}  "
                  f"{'OK ' if r['ok'] else 'FAIL'} {r['invariant']}")
        print("status:", data["status"])
    return 0 if data["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
