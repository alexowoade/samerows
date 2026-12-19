"""Blue/Red miner service for SameRows NetUID 746 (Finney testnet).

Blue: self-verifying candidate search. Rule transforms propose
candidates; each is validated in the miner's own sandbox against
edge-case micro-databases synthesized from the task DDL, and only
the lowest-logical-work survivor is submitted. Echo fallback earns
zero, honestly.
Red: schema-agnostic counterexample synthesizer (samerows.red_engine),
verified and shrunk in the sandbox before return.
Run: uvicorn neurons.miner:app --port 8091
"""
from __future__ import annotations

import os

from fastapi import FastAPI
from pydantic import BaseModel

from neurons.chain import env_config

from samerows.red_engine import candidate_databases, find_counterexample, parse_ddl
from samerows.sandbox import evaluate_rewrite, original_work
from samerows.transforms import candidates, rewrite

app = FastAPI(title="SameRows miner", version="0.4.0")
_cfg = env_config()
if os.environ.get("SAMEROWS_REQUIRE_AUTH", "").lower() in ("1", "true"):
    from neurons.auth import add_auth_middleware, sr25519_verifier
    add_auth_middleware(app, sr25519_verifier)


class BlueTask(BaseModel):
    original_sql: str
    ddl: list[str] = []
    allowed_tables: list[str] = []


class RedTask(BaseModel):
    original_sql: str
    target_sql: str
    ddl: list[str]
    allowed_tables: list[str]


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "samerows-miner",
            "chain": "finney_testnet", "network": _cfg["network"],
            "netuid": _cfg["netuid"], "dry_run": _cfg["dry_run"]}


def _literal(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


def _edge_databases(ddl: list[str]) -> list[list[str]]:
    """DDL-only plus synthesized micro-databases as setup SQL.

    Values here are miner-generated from its own schema model, escaped
    as literals; untrusted Red rows never take this path (they travel
    structurally to the worker).
    """
    databases = [list(ddl)]
    schema = parse_ddl(ddl)
    if not schema:
        return databases
    seen = set()
    # Round-robin across bug classes so null_injection/boundary
    # candidates are not truncated away on wider schemas.
    by_class: dict[str, list] = {}
    for pattern, rows in candidate_databases(schema):
        by_class.setdefault(pattern.split(":")[0], []).append(rows)
    sampled = []
    while len(sampled) < 14 and any(by_class.values()):
        for rows_list in by_class.values():
            if rows_list and len(sampled) < 14:
                sampled.append(rows_list.pop(0))
    for rows in sampled:
        setup = list(ddl)
        for table, table_rows in rows.items():
            for row in table_rows:
                setup.append(
                    f"INSERT INTO {table} VALUES "
                    f"({', '.join(_literal(v) for v in row)})")
        key = tuple(setup)
        if key not in seen:
            seen.add(key)
            databases.append(setup)
    return databases


def blue_search(task: BlueTask) -> dict:
    if not task.ddl or not task.allowed_tables:
        return rewrite(task.original_sql, task.ddl or None)
    allowed = {t.lower() for t in task.allowed_tables}
    databases = _edge_databases(task.ddl)
    try:
        baseline = original_work(task.original_sql, databases)
    except ValueError:
        return rewrite(task.original_sql, task.ddl)
    evaluated = []
    best = None
    for cand in candidates(task.original_sql, task.ddl):
        ev = evaluate_rewrite(task.original_sql, cand["rewrite_sql"],
                              databases, allowed)
        evaluated.append({"transforms": cand["transforms"],
                          "valid": ev.valid, "reason": ev.reason,
                          "logical_work": ev.logical_work})
        if ev.valid and ev.logical_work < baseline:
            if best is None or ev.logical_work < best[0]:
                best = (ev.logical_work, cand)
    if best is None:
        return {"rewrite_sql": task.original_sql,
                "transform_applied": False, "transforms": [],
                "note": "no candidate survived self-verification, "
                        "echoing original (earns zero)",
                "candidates_evaluated": evaluated,
                "baseline_work": baseline}
    work, cand = best
    return {"rewrite_sql": cand["rewrite_sql"],
            "transform_applied": True,
            "transforms": cand["transforms"],
            "note": "self-verified lowest-work candidate",
            "candidates_evaluated": evaluated,
            "baseline_work": baseline, "logical_work": work}


@app.post("/blue/rewrite")
def blue_rewrite(task: BlueTask) -> dict:
    return blue_search(task)


@app.post("/red/counterexample")
def red_counterexample(task: RedTask) -> dict:
    result = find_counterexample(task.original_sql, task.target_sql,
                                 list(task.ddl), task.allowed_tables)
    if result is None:
        return {"rows_by_table": {}, "pattern": None, "verified": False,
                "found": False}
    return {**result, "found": True}


# --- Commit-reveal endpoints -------------------------------------------
# Miner computes the payload at commit time, keeps salt+payload in
# memory, returns only the commit hash. Reveal returns salt+payload;
# the validator checks it hashes to the recorded commit, so a miner
# cannot change its answer after seeing hidden data or rivals.
import hashlib as _hashlib
import json as _json
import secrets as _secrets

from samerows.sandbox import commit_hash as _commit_hash

_commits: dict[str, dict] = {}


class BlueCommitTask(BlueTask):
    uid: int
    round_id: str


class RedCommitTask(RedTask):
    uid: int
    round_id: str
    target_canonical_hash: str


class RevealTask(BaseModel):
    uid: int
    round_id: str
    role: str


def _store_commit(role: str, uid: int, round_id: str, payload_obj) -> dict:
    payload = _json.dumps(payload_obj, sort_keys=True)
    salt = _secrets.token_hex(16)
    digest = _commit_hash(uid, salt, payload)
    _commits[f"{role}:{round_id}:{uid}"] = {
        "salt": salt, "payload": payload, "digest": digest}
    return {"commit_hash": digest, "uid": uid, "role": role}


@app.post("/blue/commit")
def blue_commit(task: BlueCommitTask) -> dict:
    result = blue_search(task)
    return _store_commit("blue", task.uid, task.round_id,
                         {"rewrite_sql": result["rewrite_sql"]})


@app.post("/red/commit")
def red_commit(task: RedCommitTask) -> dict:
    result = find_counterexample(task.original_sql, task.target_sql,
                                 list(task.ddl), task.allowed_tables)
    rows = result["rows_by_table"] if result else {}
    stored = _store_commit("red", task.uid, task.round_id, {
        "target_canonical_hash": task.target_canonical_hash,
        "rows_by_table": rows})
    return {**stored, "found": bool(result),
            "target_canonical_hash": task.target_canonical_hash}


@app.post("/reveal")
def reveal(task: RevealTask) -> dict:
    entry = _commits.pop(f"{task.role}:{task.round_id}:{task.uid}", None)
    if entry is None:
        return {"revealed": False, "reason": "no_commit_stored"}
    return {"revealed": True, "salt": entry["salt"],
            "payload": entry["payload"]}
