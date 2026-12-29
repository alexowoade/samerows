"""Realtime judge API: health, verdicts, funded bounty, rate limit,
CORS, invalid SQL. Dry-run weights only, no chain."""
from fastapi.testclient import TestClient

from gateway.judge_api import create_app
from samerows.tasks import BUGGY_REWRITE, GOOD_REWRITE, ORIGINAL_SQL


def client(**kw):
    return TestClient(create_app(**kw))


def test_health_and_task():
    c = client()
    h = c.get("/health").json()
    assert h["status"] == "ok"
    assert h["weights"] == "dry-run-only-no-chain-transaction"
    assert h["duckdb_version"]
    t = c.get("/judge/task").json()
    assert t["allowed_tables"] == ["customers", "orders"]


def test_good_survives_buggy_broken_funded_bounty():
    c = client()
    good = c.post("/judge/round",
                  json={"rewrite_sql": GOOD_REWRITE, "bond_r": 0.5}).json()
    assert good["verdict"] == "SURVIVES"
    assert good["saving_pct"] > 5
    assert good["red_break"] is False
    assert good["receipt"]["receipt_hash"]
    shown = good["display_rows"]
    assert shown["source"] == "first seeded hidden database"
    assert shown["original"]["total"] > 0
    assert shown["original"]["rows"] == shown["rewrite"]["rows"]
    assert shown["original"]["total"] == shown["rewrite"]["total"]
    assert good["dry_run_weights"]["note"].startswith("dry-run")

    est = c.post("/judge/round",
                 json={"rewrite_sql": BUGGY_REWRITE, "bond_r": 0.5}).json()
    assert est["verdict"] == "BROKEN"
    assert est["counterexample"]
    shown = est["display_rows"]
    assert shown["source"] == "Red counterexample database"
    assert shown["original"]["rows"] != shown["rewrite"]["rows"]
    assert est["bounty_payable_r"] > 0
    assert est["bounty_escrowed_r"] == 0

    fresh = c.post("/judge/round",
                   json={"rewrite_sql": BUGGY_REWRITE, "bond_r": 0}).json()
    assert fresh["verdict"] == "BROKEN"
    assert fresh["bounty_payable_r"] == 0
    assert fresh["bounty_escrowed_r"] > 0


def test_echo_no_saving_and_invalid_sql():
    c = client()
    echo = c.post("/judge/round",
                  json={"rewrite_sql": ORIGINAL_SQL}).json()
    assert echo["verdict"] == "SAME_ROWS_NO_SAVING"
    assert c.post("/judge/round",
                  json={"rewrite_sql": "DROP TABLE customers"}
                  ).status_code == 422
    assert c.post("/judge/round",
                  json={"rewrite_sql": GOOD_REWRITE, "bond_r": 9}
                  ).status_code == 422


def test_rate_limit_and_cors():
    c = client(rate_limit=1, rate_window_s=60)
    assert c.post("/judge/round",
                  json={"rewrite_sql": "SELECT 1"}).status_code in (200, 422)
    # invalid SQL still counts? No: rate check runs first, so second
    # call is limited regardless of payload validity.
    assert c.post("/judge/round",
                  json={"rewrite_sql": GOOD_REWRITE}).status_code == 429
    r = c.get("/health", headers={"Origin": "https://samerows.pages.dev"})
    assert r.headers.get("access-control-allow-origin") == \
        "https://samerows.pages.dev"
    r = c.get("/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers
