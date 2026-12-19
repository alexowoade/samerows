import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from neurons.chain import ChainAdapter
from neurons.miner import app as miner_app
from neurons.validator import app as validator_app
from samerows.generator import generate_databases
from samerows.ledger import RewardDebtLedger
from samerows.mechanism import BlueSubmission, RedSubmission, score_round
from samerows.sandbox import canonical_hash, evaluate_rewrite
from samerows.tasks import (
    ALLOWED_TABLES, BUGGY_REWRITE, COUNTEREXAMPLE_ROWS, DDL,
    GOOD_REWRITE, HIDDEN_DATABASES, ORIGINAL_SQL,
)
from samerows.transforms import rewrite

miner = TestClient(miner_app)
validator = TestClient(validator_app)

SELF_JOIN_SQL = """
SELECT c.region, COUNT(DISTINCT o1.id) AS n
FROM customers c
JOIN orders o1 ON o1.customer_id = c.id
JOIN orders o2 ON o2.customer_id = c.id
GROUP BY c.region
"""


def test_miner_self_join_transform_is_equivalent_and_cheaper():
    resp = miner.post("/blue/rewrite", json={
        "original_sql": SELF_JOIN_SQL, "ddl": DDL,
        "allowed_tables": sorted(ALLOWED_TABLES),
    })
    body = resp.json()
    assert resp.status_code == 200
    assert body["transform_applied"] is True
    assert "redundant_self_join_elimination" in body["transforms"]
    ev = evaluate_rewrite(SELF_JOIN_SQL, body["rewrite_sql"],
                          HIDDEN_DATABASES, ALLOWED_TABLES)
    assert ev.valid, ev.reason


def test_miner_distinct_and_or_transforms():
    body = rewrite("SELECT DISTINCT region, COUNT(*) AS n FROM customers GROUP BY region")
    assert body["transform_applied"] and "DISTINCT" not in body["rewrite_sql"].upper()
    body = rewrite("SELECT * FROM orders WHERE status = 'paid' OR status = 'open'")
    assert body["transform_applied"] and "IN" in body["rewrite_sql"].upper()


def test_miner_solves_hero_and_echoes_when_nothing_applies():
    # Layer 4: the miner now decorrelates the hero query natively.
    resp = miner.post("/blue/rewrite", json={
        "original_sql": ORIGINAL_SQL, "ddl": DDL,
        "allowed_tables": sorted(ALLOWED_TABLES),
    })
    body = resp.json()
    assert body["transform_applied"] is True
    assert "correlated_scalar_decorrelation" in body["transforms"]
    # Honest echo fallback remains for queries no transform covers.
    resp = miner.post("/blue/rewrite", json={
        "original_sql": "SELECT region FROM customers ORDER BY region",
        "ddl": DDL, "allowed_tables": sorted(ALLOWED_TABLES),
    })
    body = resp.json()
    assert body["transform_applied"] is False
    assert "earns zero" in body["note"]


def test_red_endpoint_breaks_inner_join_rewrite():
    resp = miner.post("/red/counterexample", json={
        "original_sql": ORIGINAL_SQL, "target_sql": BUGGY_REWRITE,
        "ddl": DDL, "allowed_tables": sorted(ALLOWED_TABLES),
    })
    body = resp.json()
    assert body["verified"] is True
    assert body["pattern"] == "orphan_parent_empty_child"
    assert len(body["rows_by_table"]["customers"]) == 1
    assert body["rows_by_table"]["orders"] == []


def test_red_endpoint_empty_for_good_rewrite():
    resp = miner.post("/red/counterexample", json={
        "original_sql": ORIGINAL_SQL, "target_sql": GOOD_REWRITE,
        "ddl": DDL, "allowed_tables": sorted(ALLOWED_TABLES),
    })
    assert resp.json()["rows_by_table"] == {}


def test_validator_scores_round_and_returns_debt():
    resp = validator.post("/round/score", json={
        "original_sql": ORIGINAL_SQL, "ddl": DDL,
        "hidden_databases": HIDDEN_DATABASES,
        "blues": [
            {"uid": 1, "sql": GOOD_REWRITE, "commit_order": 1},
            {"uid": 2, "sql": BUGGY_REWRITE, "commit_order": 2},
        ],
        "reds": [{
            "uid": 9, "target_canonical_hash": canonical_hash(BUGGY_REWRITE),
            "rows_by_table": COUNTEREXAMPLE_ROWS, "commit_order": 1,
        }],
        "allowed_tables": sorted(ALLOWED_TABLES),
    })
    body = resp.json()
    assert resp.status_code == 200
    assert body["scores"]["2"] < 0
    assert body["adjusted_scores"]["2"] == 0.0
    assert float(body["debt"]["uid:2"]) > 0
    # Capped weights: earners keep proportional shares, burn UID takes
    # the remainder on the combined view and both mechanisms.
    assert set(body["weights"]) == {"0", "1", "9"}
    assert set(body["blue_weights_mechid_0"]) == {"0", "1"}
    assert set(body["red_weights_mechid_1"]) == {"0", "9"}
    assert body["red_weights_mechid_1"]["9"] < 0.5
    assert abs(sum(body["red_weights_mechid_1"].values()) - 1.0) < 1e-9


def test_chain_adapter_guards():
    # Default adapter targets live NetUID 746 and dry-runs, touching
    # no chain. Registration stays a human btcli step; an explicitly
    # unconfigured adapter refuses weight setting.
    adapter = ChainAdapter()
    assert adapter.netuid == 746
    assert adapter.set_weights({1: 1.0})["dry_run"] is True
    try:
        adapter.register_subnet()
        raise AssertionError("registration must stay human-run")
    except NotImplementedError:
        pass
    try:
        ChainAdapter(netuid=None).set_weights({1: 1.0})
        raise AssertionError("must raise without NetUID")
    except ValueError:
        pass
    resp = validator.post("/chain/set-weights", json={"weights": {"1": 1.0}, "mechid": 1})
    assert resp.status_code == 200
    assert resp.json()["status"] == "dry_run"
    assert resp.json()["result"]["netuid"] == 746
    # With a NetUID, dry-run is the default and touches no chain.
    dry = ChainAdapter(netuid=999).set_weights({1: 0.7, 2: 0.3, 3: 0.0})
    assert dry["dry_run"] is True and dry["weights"] == {1: 0.7, 2: 0.3}
    assert dry["mechid"] == 0
    assert ChainAdapter(netuid=999).set_weights({9: 1.0}, mechid=1)["mechid"] == 1
    # Mainnet is refused without an explicit human override.
    try:
        ChainAdapter(network="finney", netuid=1).set_weights({1: 1.0}, dry_run=False)
        raise AssertionError("mainnet must be refused")
    except PermissionError:
        pass


def test_generator_deterministic_by_seed():
    assert generate_databases(42) == generate_databases(42)
    assert generate_databases(42) != generate_databases(43)
    databases = generate_databases(7, count=3)
    assert len(databases) == 3
    # Database 0 is empty tables: DDL only, no inserts.
    assert not any("INSERT" in stmt for stmt in databases[0])
    # Edge database carries the customer with no orders.
    assert any("region_x" in stmt for stmt in databases[1])


def test_generated_databases_run_and_good_rewrite_holds():
    databases = generate_databases(123, count=3)
    ev = evaluate_rewrite(ORIGINAL_SQL, GOOD_REWRITE, databases, ALLOWED_TABLES)
    assert ev.valid, ev.reason


def test_ledger_offsets_future_rewards():
    ledger = RewardDebtLedger()
    adjusted = ledger.apply({2: -0.16, 1: 0.30})
    assert adjusted == {2: 0.0, 1: 0.30}
    assert ledger.debt == {2: 0.16}
    adjusted = ledger.apply({2: 0.10})
    assert adjusted == {2: 0.0}
    assert abs(ledger.debt[2] - 0.06) < 1e-9
    adjusted = ledger.apply({2: 0.20})
    assert abs(adjusted[2] - 0.14) < 1e-9
    assert ledger.debt == {}
    weights = RewardDebtLedger.weights_from(adjusted)
    # Capped, not normalized up: 0.14 share, remainder burns.
    assert abs(weights[2] - 0.14) < 1e-9
    assert abs(weights[0] - 0.86) < 1e-9


def test_ledger_carries_across_rounds_in_mechanism():
    ledger = RewardDebtLedger()
    score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(2, BUGGY_REWRITE, 1)],
        [RedSubmission(9, canonical_hash(BUGGY_REWRITE), COUNTEREXAMPLE_ROWS, 1)],
        ALLOWED_TABLES, ledger=ledger,
    )
    assert ledger.debt.get("uid:2", 0) > 0
    debt_before = ledger.debt["uid:2"]
    result = score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(2, GOOD_REWRITE, 1)], [],
        ALLOWED_TABLES, ledger=ledger,
    )
    # Positive score first repays debt, so adjusted is smaller than raw.
    assert result.adjusted_scores[2] < result.scores[2]
    assert ledger.debt.get("uid:2", 0) < debt_before
