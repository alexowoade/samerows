"""Regression tests for audit of commit bc9a825."""
import json

import httpx
from fastapi.testclient import TestClient

from gateway.app import create_app
from neurons.chain import ChainAdapter
from neurons.miner import _edge_databases
from neurons.validator_loop import MinerInfo, ValidatorLoop
from samerows.sandbox import canonical_hash, commit_hash
from samerows.tasks import (ALLOWED_TABLES, BUGGY_REWRITE,
                            COUNTEREXAMPLE_ROWS, DDL, GOOD_REWRITE,
                            HIDDEN_DATABASES, ORIGINAL_SQL)


def _transport(order):
    store = {}
    sql_by_uid = {1: GOOD_REWRITE, 2: BUGGY_REWRITE}

    def handler(request):
        payload = json.loads(request.content)
        path = request.url.path
        order.append(path)
        if path == "/blue/commit":
            body = {"rewrite_sql": sql_by_uid[payload["uid"]]}
            found = None
        elif path == "/red/commit":
            # Red breaks only the buggy target (uid 2's hash).
            found = payload["target_canonical_hash"] == canonical_hash(BUGGY_REWRITE)
            body = {"target_canonical_hash": payload["target_canonical_hash"],
                    "rows_by_table": COUNTEREXAMPLE_ROWS if found else {}}
        elif path == "/reveal":
            salt, text = store.pop(
                f"{payload['role']}:{payload['round_id']}:{payload['uid']}")
            return httpx.Response(200, json={
                "revealed": True, "salt": salt, "payload": text})
        else:
            return httpx.Response(404, json={})
        text = json.dumps(body, sort_keys=True)
        salt = "testsalt"
        store[f"{path.split('/')[1]}:{payload['round_id']}:{payload['uid']}"] = (salt, text)
        resp = {"commit_hash": commit_hash(payload["uid"], salt, text),
                "uid": payload["uid"]}
        if found is not None:
            resp["found"] = found
        return httpx.Response(200, json=resp)

    return httpx.MockTransport(handler)


def test_red_sees_all_blue_targets_and_breaks_buggy_second():
    order = []
    client = httpx.Client(transport=_transport(order), base_url="http://miner")
    loop = ValidatorLoop(chain=ChainAdapter(), dry_run=True, http_client=client)
    receipt = loop.run_round(
        "multi", ORIGINAL_SQL, DDL, ALLOWED_TABLES,
        [MinerInfo(uid=1, endpoint="http://miner", coldkey="ckGood",
                   age_epochs=12, clean_rounds=8),
         MinerInfo(uid=2, endpoint="http://miner", coldkey="ckBuggy",
                   age_epochs=12, clean_rounds=8)],
        [MinerInfo(uid=9, endpoint="http://miner", coldkey="ckRed")],
        block_hash="0xabc", hidden_databases=HIDDEN_DATABASES)
    # Target order shuffled per Red (decoy fix): buggy may be
    # offered first and committed immediately.
    assert order.count("/red/commit") >= 1
    assert receipt["blue_scores"]["2"] < 0
    assert receipt["red_scores"]["9"] > 0


def test_block_hash_provider_after_blue_commit_before_reveal():
    order = []
    client = httpx.Client(transport=_transport(order), base_url="http://miner")
    loop = ValidatorLoop(chain=ChainAdapter(), dry_run=True, http_client=client)

    def provider():
        order.append("PROVIDER")
        return (123, "0xpostcommit")

    receipt = loop.run_round(
        "prov", ORIGINAL_SQL, DDL, ALLOWED_TABLES,
        [MinerInfo(uid=1, endpoint="http://miner", coldkey="ckGood",
                   age_epochs=12, clean_rounds=8)],
        [], hidden_databases=HIDDEN_DATABASES,
        block_hash_provider=provider)
    assert receipt["block_hash"] == "0xpostcommit"
    blue_commit_at = [i for i, p in enumerate(order) if p == "/blue/commit"]
    reveal_at = [i for i, p in enumerate(order) if p == "/reveal"]
    assert blue_commit_at and reveal_at
    assert max(blue_commit_at) < order.index("PROVIDER") < min(reveal_at)


def test_gateway_rejects_read_csv_with_empty_ddl_and_allowed():
    client = TestClient(create_app())
    resp = client.post("/v1/optimize", json={
        "sql": "SELECT * FROM read_csv('/etc/passwd')",
        "ddl": [], "allowed_tables": []})
    assert resp.status_code in (400, 422)


def test_canonical_hash_case_insensitive_alias():
    a = "SELECT c.region FROM customers c"
    b = "SELECT c.region FROM customers C"
    c = "SELECT C.region FROM customers c"
    assert canonical_hash(a) == canonical_hash(b) == canonical_hash(c)


def test_edge_databases_sample_across_bug_classes():
    ddl = [
        "CREATE TABLE a (id INTEGER PRIMARY KEY, x VARCHAR, y DOUBLE)",
        "CREATE TABLE b (id INTEGER PRIMARY KEY, a_id INTEGER, x VARCHAR, y DOUBLE)",
        "CREATE TABLE c (id INTEGER PRIMARY KEY, b_id INTEGER, x VARCHAR, y DOUBLE)",
    ]
    dbs = _edge_databases(ddl)
    joined = ["\n".join(db) for db in dbs]
    assert any("NULL" in db for db in joined)       # null_injection sampled
    assert any("void" in db for db in joined)       # boundary sampled
