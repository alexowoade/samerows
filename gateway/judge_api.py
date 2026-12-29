"""SameRows realtime judge API.

POST /judge/round  {rewrite_sql, bond_r} -> runs the rewrite in the
DuckDB sandbox on seeded hidden databases, lets the Red engine hunt a
counterexample, settles slash / funded bounty through the real
mechanism (score_round), and returns dry-run weights plus a receipt.

Honest scope: this is a realtime validator round on this server.
Weights are DRY-RUN ONLY: nothing is submitted to chain, no wallet,
no secrets. Rate limited per client IP. CORS only for the proof site.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from collections import defaultdict, deque

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field

from samerows.ledger import RewardDebtLedger
from samerows.mechanism import (BlueSubmission, RedSubmission,
                                config_hash, score_round)
from samerows.red_engine import find_counterexample
from samerows.sandbox import (canonical_hash, check_counterexample,
                              duckdb_pin_error, duckdb_version,
                              run_query, validate_sql)
from samerows.tasks import (ALLOWED_TABLES, COUNTEREXAMPLE_ROWS, DDL,
                           ORIGINAL_SQL)

BLUE_UID, RED_UID = 1, 2
MAX_SQL = 4000


class JudgeRoundRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rewrite_sql: str = Field(min_length=1, max_length=MAX_SQL)
    bond_r: float = Field(default=0.5, ge=0.0, le=0.5)


def _hidden_databases(seed: int) -> list[list[str]]:
    """Seeded normal hidden DBs: every customer has orders, so a
    plausible-but-wrong rewrite passes Blue validation and Red's
    counterexample is what breaks it (challenge-window design).
    Sizes kept judge-fast; work is still real DuckDB logical work."""
    dbs = []
    for i, (customers, orders) in enumerate(
            [(120, 1800), (80, 1200), (160, 2400)]):
        offset = (seed + i * 7919) % 1000
        dbs.append(DDL + [
            f"INSERT INTO customers SELECT i, 'region_' || (i % 5) "
            f"FROM range({customers}) AS t(i)",
            f"INSERT INTO orders SELECT i, i % {customers}, "
            f"((i + {offset}) % 97) + 0.5, "
            f"CASE WHEN (i + {offset}) % 3 = 0 THEN 'paid' "
            f"WHEN (i + {offset}) % 3 = 1 THEN 'open' ELSE 'void' END "
            f"FROM range({orders}) AS t(i)",
        ])
    return dbs


_RED_CACHE: dict[str, dict | None] = {}

# Known-shape counterexamples tried first (verified in sandbox each
# time); full Red engine hunt only if these do not break it.
_FAST_COUNTEREXAMPLES = [
    ("orphan_customer_no_orders", COUNTEREXAMPLE_ROWS),
    ("unpaid_status_counted_as_paid",
     {"customers": [[1, "region_x"]],
      "orders": [[1, 1, 10.0, "pending"]]}),
]


def _red_hunt(rewrite_sql: str) -> dict | None:
    # Cache key is the RAW SQL hash, not canonical_hash: canonical
    # form strips output aliases, but the sandbox treats different
    # column names as a break, so a renamed-column variant cached
    # first made the correct version return BROKEN.
    digest = hashlib.sha256(rewrite_sql.encode()).hexdigest()
    if digest in _RED_CACHE:
        return _RED_CACHE[digest]
    found = None
    for pattern, rows in _FAST_COUNTEREXAMPLES:
        is_break, _ = check_counterexample(
            ORIGINAL_SQL, rewrite_sql, DDL, ALLOWED_TABLES,
            rows_by_table=rows)
        if is_break:
            found = {"rows_by_table": rows, "pattern": pattern,
                     "verified": True}
            break
    if found is None:
        found = find_counterexample(ORIGINAL_SQL, rewrite_sql, DDL,
                                    ALLOWED_TABLES)
    if len(_RED_CACHE) < 256:
        _RED_CACHE[digest] = found
    return found


def git_sha() -> str | None:
    """Deployed code identity for /health and receipts.

    config_hash covers mechanism constants/versions, not code. The
    operator sets SAMEROWS_GIT_SHA at deploy; unset means unknown,
    never invented.
    """
    return os.environ.get("SAMEROWS_GIT_SHA", "").strip() or None


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


DISPLAY_ROW_CAP = 20


def _display_rows(sql, setup, rows_by_table=None):
    """Rows for the judge page boxes: plain values, capped, with the
    true total so a capped box never looks complete."""
    result = run_query(setup, sql, rows_by_table=rows_by_table,
                       allowed_tables=ALLOWED_TABLES)
    if "error" in result:
        return {"rows": [], "total": 0, "error": str(result["error"])}
    rows = [[cell[1] if isinstance(cell, (list, tuple)) and len(cell) == 2
             else cell for cell in row] for row in result["rows"]]
    # Display only: the query has no ORDER BY, so sort for a stable
    # side-by-side box instead of plan-order noise.
    rows.sort(key=repr)
    return {"rows": rows[:DISPLAY_ROW_CAP], "total": len(rows),
            "error": None}



def create_app(rate_limit: int | None = None,
               rate_window_s: float | None = None) -> FastAPI:
    app = FastAPI(title="SameRows realtime judge API", version="1.0.0")
    origins = [o.strip() for o in os.environ.get(
        "SAMEROWS_CORS_ORIGINS",
        "https://samerows.pages.dev").split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware, allow_origins=origins,
        allow_methods=["GET", "POST"], allow_headers=["Content-Type"])
    app.state.rate_limit = (
        rate_limit if rate_limit is not None
        else _env_int("SAMEROWS_JUDGE_RATE_LIMIT", 10))
    app.state.rate_window_s = (
        rate_window_s if rate_window_s is not None
        else float(_env_int("SAMEROWS_JUDGE_RATE_WINDOW_S", 60)))
    app.state.rounds_run = 0
    # Each round spawns DuckDB workers (up to 256MB each); cap
    # concurrent rounds so judge traffic cannot OOM the service.
    app.state.round_semaphore = threading.Semaphore(
        max(1, _env_int("SAMEROWS_JUDGE_MAX_CONCURRENT", 2)))
    hits: dict[str, deque] = defaultdict(deque)

    def check_rate_limit(request: Request) -> None:
        # Behind Caddy the real client is the first X-Forwarded-For hop.
        fwd = request.headers.get("x-forwarded-for", "")
        client = (fwd.split(",")[0].strip() if fwd
                  else (request.client.host if request.client
                        else "unknown"))
        now = time.monotonic()
        window = hits[client]
        while window and window[0] <= now - app.state.rate_window_s:
            window.popleft()
        if len(window) >= app.state.rate_limit:
            raise HTTPException(
                status_code=429,
                detail=f"rate limit exceeded: {app.state.rate_limit} "
                       f"rounds per {app.state.rate_window_s:g}s "
                       "per client")
        window.append(now)

    @app.get("/health")
    def health() -> dict:
        pin_error = duckdb_pin_error()
        return {"status": "ok" if pin_error is None else "degraded",
                "service": "samerows-judge-api",
                "mode": "realtime-validator-round",
                "weights": "dry-run-only-no-chain-transaction",
                "duckdb_version": duckdb_version(),
                "duckdb_pin_error": pin_error,
                "config_hash": config_hash(),
                "git_sha": git_sha(),
                "rounds_run": app.state.rounds_run,
                "rate_limit": app.state.rate_limit,
                "rate_window_s": app.state.rate_window_s}

    @app.get("/judge/task")
    def task() -> dict:
        return {"task_id": "hero-correlated-subquery",
                "ddl": DDL, "original_sql": ORIGINAL_SQL,
                "allowed_tables": sorted(ALLOWED_TABLES),
                "note": "Submit a rewrite of original_sql. Hidden "
                        "databases are seeded per round on the server "
                        "(every customer has orders, so plausible-but-"
                        "wrong rewrites pass validation and Red is the "
                        "test; live validator databases also include "
                        "edge cases). Red tries known-shape "
                        "counterexamples first, then the full hunt."}

    @app.post("/judge/round")
    def judge_round(req: JudgeRoundRequest, request: Request) -> dict:
        if not app.state.round_semaphore.acquire(blocking=False):
            raise HTTPException(
                status_code=503,
                detail="judge busy: too many concurrent rounds, retry")
        try:
            return _judge_round(req, request)
        finally:
            app.state.round_semaphore.release()

    def _judge_round(req: JudgeRoundRequest, request: Request) -> dict:
        check_rate_limit(request)
        pin_error = duckdb_pin_error()
        if pin_error:
            raise HTTPException(status_code=503, detail=pin_error)
        ok, reason = validate_sql(req.rewrite_sql, ALLOWED_TABLES)
        if not ok:
            raise HTTPException(status_code=422,
                                detail=f"invalid sql: {reason}")
        started = time.monotonic()
        seed = secrets.randbits(31)
        hidden = _hidden_databases(seed)
        # Red hunts even when hidden DBs reject the rewrite: the
        # counterexample is the judge-visible proof either way.
        red_break = _red_hunt(req.rewrite_sql)
        ledger = RewardDebtLedger(
            holdback={f"uid:{BLUE_UID}": req.bond_r})
        reds = []
        if red_break:
            reds = [RedSubmission(
                RED_UID, canonical_hash(req.rewrite_sql),
                red_break["rows_by_table"], 1)]
        result = score_round(
            ORIGINAL_SQL, DDL, hidden,
            [BlueSubmission(BLUE_UID, req.rewrite_sql, 1)],
            reds, ALLOWED_TABLES, ledger=ledger,
            task_id="hero-correlated-subquery")
        app.state.rounds_run += 1
        # Verdict comes from score_round settlement, not from the
        # hunt alone: a hunt result the mechanism rejects (or a
        # cache artefact) must not display BROKEN beside a positive
        # Blue score.
        broken = result.blue_scores.get(BLUE_UID, 0.0) < 0
        blue_receipt = next(
            (r for r in result.receipts if r.get("role") == "blue"), {})
        red_receipt = next(
            (r for r in result.receipts if r.get("role") == "red"), {})
        hidden_valid = bool(blue_receipt.get("valid"))
        hidden_reason = blue_receipt.get("reason", "")
        work_before = blue_receipt.get("baseline_work")
        work_after = (blue_receipt.get("logical_work")
                      if hidden_valid else None)
        # Rows the judge page shows: on the counterexample database
        # when Red broke it (the differing rows are the proof), else
        # on the first seeded hidden database.
        if red_break:
            rows_source = "Red counterexample database"
            display_original = _display_rows(
                ORIGINAL_SQL, DDL, red_break["rows_by_table"])
            display_rewrite = _display_rows(
                req.rewrite_sql, DDL, red_break["rows_by_table"])
        else:
            rows_source = "first seeded hidden database"
            display_original = _display_rows(ORIGINAL_SQL, hidden[0])
            display_rewrite = _display_rows(req.rewrite_sql, hidden[0])
        receipt = {
            "round_id": f"judge-{seed}",
            "mode": "realtime-validator-round-dry-run-weights",
            "task_id": "hero-correlated-subquery",
            "seed": seed,
            "rewrite_sql": req.rewrite_sql,
            "bond_r": req.bond_r,
            "hidden_databases": len(hidden),
            "hidden_valid": hidden_valid,
            "hidden_reason": hidden_reason,
            "work_before": work_before,
            "work_after": work_after,
            "red_break": broken,
            "counterexample": (red_break["rows_by_table"]
                               if red_break else None),
            "blue_score": result.blue_scores.get(BLUE_UID, 0.0),
            "red_score": result.red_scores.get(RED_UID, 0.0),
            "break_stake_r": red_receipt.get("break_stake", 0.0),
            "slash_nominal_r": red_receipt.get("slash_nominal", 0.0),
            "slash_collected_r": result.slash_collected.get(
                BLUE_UID, 0.0),
            "bounty_payable_r": result.bounty_payable.get(RED_UID, 0.0),
            "bounty_escrowed_r": result.bounty_escrowed.get(
                RED_UID, 0.0),
            "dry_run_weights_mechid0": {
                str(k): v for k, v in result.blue_weights.items()},
            "dry_run_weights_mechid1": {
                str(k): v for k, v in result.red_weights.items()},
            "duckdb_version": duckdb_version(),
            "config_hash": config_hash(),
            "git_sha": git_sha(),
            "signature": None,
            "signer_hotkey": None,
        }
        payload = {k: v for k, v in receipt.items()
                   if k not in ("signature", "signer_hotkey")}
        receipt["receipt_hash"] = hashlib.sha256(
            json.dumps(payload, sort_keys=True).encode()).hexdigest()
        saving_pct = None
        if hidden_valid and work_before and work_after is not None:
            saving_pct = round(
                100.0 * (work_before - work_after) / work_before, 2)
        return {
            "verdict": ("BROKEN" if broken else
                        "SURVIVES" if hidden_valid and saving_pct
                        and saving_pct > 5 else
                        "SAME_ROWS_NO_SAVING" if hidden_valid else "INVALID"),
            "hidden_valid": hidden_valid,
            "hidden_reason": hidden_reason,
            "work_before": work_before,
            "work_after": work_after,
            "saving_pct": saving_pct,
            "red_break": broken,
            "counterexample": receipt["counterexample"],
            "counterexample_pattern": (red_break["pattern"]
                                       if red_break else None),
            "display_rows": {
                "source": rows_source,
                "original": display_original,
                "rewrite": display_rewrite},
            "blue_score": receipt["blue_score"],
            "red_score": receipt["red_score"],
            "break_stake_r": receipt["break_stake_r"],
            "slash_nominal_r": receipt["slash_nominal_r"],
            "slash_collected_r": receipt["slash_collected_r"],
            "bounty_payable_r": receipt["bounty_payable_r"],
            "bounty_escrowed_r": receipt["bounty_escrowed_r"],
            "dry_run_weights": {
                "mechid0_blue": receipt["dry_run_weights_mechid0"],
                "mechid1_red": receipt["dry_run_weights_mechid1"],
                "note": "dry-run only, no chain transaction"},
            "elapsed_s": round(time.monotonic() - started, 3),
            "receipt": receipt,
        }

    return app


app = create_app()
