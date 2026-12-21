"""Layer 7: gateway FastAPI app (in-memory jobs, rate limit, receipts)."""
from fastapi.testclient import TestClient

from gateway.app import create_app
from samerows.tasks import ALLOWED_TABLES, DDL, ORIGINAL_SQL


def test_health_and_openapi():
    client = TestClient(create_app())
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    spec = client.get("/openapi.json")
    assert spec.status_code == 200
    assert "/v1/optimize" in spec.json()["paths"]


def test_optimize_hero_job_and_receipt():
    client = TestClient(create_app())
    r = client.post("/v1/optimize", json={
        "sql": ORIGINAL_SQL, "ddl": DDL,
        "allowed_tables": sorted(ALLOWED_TABLES)})
    assert r.status_code == 200
    job = r.json()
    assert job["status"] == "completed"
    assert job["verified"] is True
    result = job["result"]
    assert result["transform_applied"] is True
    assert result["work_after"] < result["work_before"]
    assert result["reduction_pct"] > 0
    assert job["receipt_hash"] == result["receipt"]["receipt_hash"]

    fetched = client.get(f"/v1/jobs/{job['job_id']}")
    assert fetched.status_code == 200
    assert fetched.json()["job_id"] == job["job_id"]
    assert client.get("/v1/jobs/nope").status_code == 404

    ok = client.post("/v1/receipts/verify",
                     json={"receipt": result["receipt"]})
    assert ok.json()["valid"] is True
    tampered = dict(result["receipt"], work_after=1)
    bad = client.post("/v1/receipts/verify", json={"receipt": tampered})
    assert bad.json()["valid"] is False


def test_optimize_rejects_disallowed_table():
    client = TestClient(create_app())
    r = client.post("/v1/optimize", json={
        "sql": "SELECT * FROM secrets", "ddl": DDL,
        "allowed_tables": sorted(ALLOWED_TABLES)})
    assert r.status_code == 422


def test_rate_limit_429():
    client = TestClient(create_app(rate_limit=2, rate_window_s=60))
    payload = {"sql": "SELECT 1"}  # no DDL: cheap echo path
    assert client.post("/v1/optimize", json=payload).status_code == 200
    assert client.post("/v1/optimize", json=payload).status_code == 200
    assert client.post("/v1/optimize", json=payload).status_code == 429


def test_zero_pii_rejections():
    client = TestClient(create_app())
    # INSERT as the query
    r = client.post("/v1/optimize", json={
        "sql": "INSERT INTO orders VALUES (1, 2, 3.0, 'paid')",
        "ddl": DDL, "allowed_tables": sorted(ALLOWED_TABLES)})
    assert r.status_code == 422
    # COPY in DDL payload
    r = client.post("/v1/optimize", json={
        "sql": "SELECT region FROM customers",
        "ddl": DDL + ["COPY orders FROM 'orders.csv'"],
        "allowed_tables": sorted(ALLOWED_TABLES)})
    assert r.status_code == 422
    # INSERT smuggled as a DDL entry
    r = client.post("/v1/optimize", json={
        "sql": "SELECT region FROM customers",
        "ddl": ["INSERT INTO customers VALUES (1, 'x')"]})
    assert r.status_code == 422
    # row-data payload field (extra=forbid)
    r = client.post("/v1/optimize", json={
        "sql": "SELECT region FROM customers", "ddl": DDL,
        "rows": [[1, "region_x"]]})
    assert r.status_code == 422
