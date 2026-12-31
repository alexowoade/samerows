"""Opus audit fixes, 27 Dec 2026.

Covers: recursive-CTE rejection, timeout-retry break, worker-failed
not a break, holdback bond release + lifetime self-attack,
cosmetic-variant reward sharing, standing-best screen eviction,
judge cache raw-key + verdict from settlement, DECIMAL exactness,
site fallback rules.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samerows import sandbox
from samerows.ledger import RewardDebtLedger
from samerows.mechanism import BlueSubmission, RedSubmission, score_round
from samerows.sandbox import canonical_hash, check_counterexample, validate_sql
from samerows.tasks import (
    ALLOWED_TABLES, BUGGY_STATUS_REWRITE, DDL, GOOD_REWRITE,
    HIDDEN_DATABASES, ORIGINAL_SQL,
)

ROOT = Path(__file__).resolve().parents[1]


def test_recursive_cte_rejected():
    ok, reason = validate_sql(
        "WITH RECURSIVE t(x) AS (SELECT 1 UNION ALL "
        "SELECT x + 1 FROM t) SELECT * FROM t", {"t"})
    assert not ok and reason == "recursive_cte_forbidden"


def test_timeout_after_retry_is_break_worker_failed_is_not(monkeypatch):
    calls = {"n": 0}

    def fake_run_query(setup, sql, timeout_s=2.0, rows_by_table=None,
                       allowed_tables=None):
        if sql == ORIGINAL_SQL:
            return {"rows": [], "schema": [], "logical_work": 1}
        calls["n"] += 1
        return {"error": "timeout"}

    monkeypatch.setattr(sandbox, "run_query", fake_run_query)
    is_break, reason = check_counterexample(
        ORIGINAL_SQL, GOOD_REWRITE, DDL, ALLOWED_TABLES,
        rows_by_table={"customers": [[1, "x"]], "orders": []})
    assert is_break and reason == "candidate_timeout_after_retry"
    assert calls["n"] == 2  # initial + 4x retry

    def fake_worker_failed(setup, sql, timeout_s=2.0,
                           rows_by_table=None, allowed_tables=None):
        if sql == ORIGINAL_SQL:
            return {"rows": [], "schema": [], "logical_work": 1}
        return {"error": "worker_failed: boom"}

    monkeypatch.setattr(sandbox, "run_query", fake_worker_failed)
    is_break, reason = check_counterexample(
        ORIGINAL_SQL, GOOD_REWRITE, DDL, ALLOWED_TABLES,
        rows_by_table={"customers": [[1, "x"]], "orders": []})
    assert not is_break and "worker_failed" in reason


def _good_round(ledger, uid=1, coldkey="est"):
    return score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(uid, GOOD_REWRITE, 1, coldkey=coldkey,
                        clean_rounds=5)],
        [], ALLOWED_TABLES, ledger=ledger)


def test_bond_releases_on_clean_earning_round():
    ledger = RewardDebtLedger(holdback={"ck:est": 0.4})
    r = _good_round(ledger)
    releases = [x for x in r.receipts
                if x.get("role") == "holdback_release"]
    assert len(releases) == 1
    assert releases[0]["released"] == pytest.approx(0.1)  # 25% of 0.4
    assert releases[0]["credited"] == pytest.approx(0.1)


def test_lifetime_self_attack_loses_vs_honest_release():
    # Honest path: bond releases over clean rounds.
    honest_ledger = RewardDebtLedger(holdback={"ck:est": 0.4})
    honest_total = 0.0
    for _ in range(8):
        r = _good_round(honest_ledger)
        honest_total += sum(
            x["credited"] for x in r.receipts
            if x.get("role") == "holdback_release")
    # Attack path: break own buggy rewrite from a second coldkey,
    # recover at most 80% of seized bond, forfeit all releases.
    attack_ledger = RewardDebtLedger(holdback={"ck:est": 0.4})
    rows = {"customers": [[1, "x"]], "orders": [[0, 1, 0, "x"]]}
    r = score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(1, BUGGY_STATUS_REWRITE, 1, coldkey="est",
                        clean_rounds=5)],
        [RedSubmission(2, canonical_hash(BUGGY_STATUS_REWRITE), rows, 2,
                       coldkey="attacker")],
        ALLOWED_TABLES, ledger=attack_ledger,
        standing_best={"task_id": None, "sql": GOOD_REWRITE,
                       "work": 1506})
    recovered = r.bounty_payable.get(2, 0.0)
    seized = r.slash_collected.get(1, 0.0)
    assert recovered <= 0.8 * seized + 1e-12
    assert honest_total > recovered


def test_cosmetic_variant_cannot_crowd_out_best_saving():
    variant = GOOD_REWRITE.replace(
        "SUM(CASE WHEN status = 'paid' THEN amount END)",
        "SUM(CASE WHEN status = 'paid' THEN amount ELSE NULL END)")
    assert canonical_hash(variant) != canonical_hash(GOOD_REWRITE)
    r = score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(1, GOOD_REWRITE, 1, coldkey="a",
                        clean_rounds=5),
         BlueSubmission(2, variant, 2, coldkey="b", clean_rounds=5)],
        [], ALLOWED_TABLES, ledger=RewardDebtLedger())
    solo = _good_round(RewardDebtLedger())
    total = r.blue_scores[1] + r.blue_scores[2]
    assert total == pytest.approx(solo.blue_scores[1], rel=1e-9)
    # Winner-take-all: equal-work cosmetic variant committed second
    # earns zero; it cannot dilute the best rewrite's saving.
    assert r.blue_scores[1] == pytest.approx(solo.blue_scores[1],
                                             rel=1e-9)
    assert r.blue_scores[2] == 0.0


def test_standing_best_screen_evicts_broken_candidate():
    def screener(original, sql, ddl, allowed):
        if "NOT IN" in sql:
            return {"pattern": "test_break", "rows_by_table": {}}
        return None

    r = score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(1, BUGGY_STATUS_REWRITE, 1, coldkey="a",
                        clean_rounds=5)],
        [], ALLOWED_TABLES, ledger=RewardDebtLedger(),
        standing_screener=screener)
    assert r.new_standing_best is None
    assert any(x.get("role") == "standing_best_screen"
               for x in r.receipts)


def test_decimal_amounts_exact():
    assert "DECIMAL" in DDL[1] and "DOUBLE" not in DDL[1]


def test_judge_cache_key_is_raw_sql():
    src = (ROOT / "gateway" / "judge_api.py").read_text()
    assert "hashlib.sha256(rewrite_sql.encode())" in src
    assert "broken = result.blue_scores.get(BLUE_UID, 0.0) < 0" in src


def test_site_fallback_rules():
    html = (ROOT / "site" / "index.html").read_text()
    assert "if (e.isNetwork && !custom) return runBrowserFallback();" in html
    assert "var r = await runLiveTest();" in html
    assert "runLiveTest();\n\n/* ---------- 1-row" not in html
    assert "paid on chain" not in html
    assert "Finney" not in html
