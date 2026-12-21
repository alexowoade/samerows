"""FastAPI gateway: POST /v1/optimize, GET /v1/jobs/{id},
POST /v1/receipts/verify, GET /health. OpenAPI at /docs.

Compute is synchronous (the job is already completed when returned);
jobs live in process memory and vanish on restart. Rate limiting is a
simple per-client sliding window, configurable via
SAMEROWS_GATEWAY_RATE_LIMIT (requests, default 60) and
SAMEROWS_GATEWAY_RATE_WINDOW_S (seconds, default 60). No auth and no
billing: do not expose this publicly as-is.
"""
from __future__ import annotations

import os
import time
import uuid
from collections import defaultdict, deque

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from neurons.miner import BlueTask, blue_search
from samerows.receipt import make_receipt, verify_receipt
from samerows.dialects import transpile_all
from samerows.red_engine import find_counterexample
from samerows.sandbox import validate_sql
from samerows.zero_pii import (parse_schema_ddl, reject_row_data_keys,
                                validate_query_sql)


class OptimizeRequest(BaseModel):
    # extra="forbid": a payload carrying rows/data/records fields is
    # rejected with 422 before any compute. Zero-PII by construction.
    model_config = ConfigDict(extra="forbid")

    sql: str
    ddl: list[str] = []
    allowed_tables: list[str] = []


class ReceiptVerifyRequest(BaseModel):
    receipt: dict


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def create_app(rate_limit: int | None = None,
               rate_window_s: float | None = None) -> FastAPI:
    app = FastAPI(title="SameRows gateway", version="0.1.0")
    app.state.jobs: dict[str, dict] = {}
    app.state.rate_limit = (
        rate_limit if rate_limit is not None
        else _env_int("SAMEROWS_GATEWAY_RATE_LIMIT", 60))
    app.state.rate_window_s = (
        rate_window_s if rate_window_s is not None
        else float(_env_int("SAMEROWS_GATEWAY_RATE_WINDOW_S", 60)))
    hits: dict[str, deque] = defaultdict(deque)

    def check_rate_limit(request: Request) -> None:
        client = request.client.host if request.client else "unknown"
        now = time.monotonic()
        window = hits[client]
        while window and window[0] <= now - app.state.rate_window_s:
            window.popleft()
        if len(window) >= app.state.rate_limit:
            raise HTTPException(
                status_code=429,
                detail=f"rate limit exceeded: {app.state.rate_limit} "
                       f"requests per {app.state.rate_window_s:g}s "
                       "per client")
        window.append(now)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "service": "samerows-gateway",
                "jobs_in_memory": len(app.state.jobs),
                "rate_limit": app.state.rate_limit,
                "rate_window_s": app.state.rate_window_s}

    @app.post("/v1/optimize")
    def optimize(req: OptimizeRequest, request: Request) -> dict:
        check_rate_limit(request)
        # Zero-PII guards: query must be a single SELECT (no
        # INSERT/COPY/UPDATE/DELETE), DDL must be CREATE TABLE schema
        # only, and no row-shaped keys anywhere in the payload.
        try:
            reject_row_data_keys(req.model_dump())
            validate_query_sql(req.sql)
            ddl, schema_tables = parse_schema_ddl(req.ddl)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        allowed = {t.lower() for t in req.allowed_tables} \
            or schema_tables
        # Always allowlist-validate, even with empty ddl/allowed:
        # table functions like read_csv must never slip through.
        ok, reason = validate_sql(req.sql, allowed)
        if not ok:
            raise HTTPException(status_code=422,
                                detail=f"invalid sql: {reason}")
        result = blue_search(BlueTask(
            original_sql=req.sql, ddl=ddl,
            allowed_tables=sorted(allowed)))
        work_before = result.get("baseline_work")
        red_break = None
        if result.get("transform_applied") and ddl:
            red_break = find_counterexample(
                req.sql, result["rewrite_sql"], ddl, sorted(allowed))
        survived_red = red_break is None
        verified = bool(result.get("transform_applied")
                        and result.get("logical_work") is not None
                        and survived_red)
        work_after = result.get("logical_work", work_before)
        reduction_pct = None
        if work_before and work_after is not None:
            reduction_pct = round(
                100.0 * (work_before - work_after) / work_before, 2)
        receipt = make_receipt(req.sql, result["rewrite_sql"],
                               result.get("transforms", []),
                               work_before, work_after, verified)
        job = {
            "job_id": uuid.uuid4().hex,
            "status": "completed",
            "verified": verified,
            "receipt_hash": receipt["receipt_hash"],
            "result": {
                "rewrite_sql": result["rewrite_sql"],
                "transform_applied": bool(
                    result.get("transform_applied")),
                "transforms": result.get("transforms", []),
                "work_before": work_before,
                "work_after": work_after,
                "reduction_pct": reduction_pct,
                "verified": verified,
                "survived_red_challenge": survived_red,
                "red_counterexample": red_break,
                "dialect_hazards": transpile_all(result["rewrite_sql"]),
                "note": result.get("note", ""),
                "receipt": receipt,
                "receipt_hash": receipt["receipt_hash"],
            },
        }
        app.state.jobs[job["job_id"]] = job
        return job

    @app.get("/v1/jobs/{job_id}")
    def get_job(job_id: str) -> dict:
        job = app.state.jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job not found "
                                "(jobs are in-memory and lost on restart)")
        return job

    @app.post("/v1/receipts/verify")
    def verify(req: ReceiptVerifyRequest) -> dict:
        return {"valid": verify_receipt(req.receipt),
                "receipt_hash": req.receipt.get("receipt_hash")}

    return app


app = create_app()
