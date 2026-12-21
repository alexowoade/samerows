"""Deliberately buggy Blue miner for the live006 Red-break round.

Demo task only: /blue/commit always commits BUGGY_REWRITE (inner
join drops customers with no orders), /red/commit delegates to the
real Red engine. Run on a second port beside the honest miner:

  SAMEROWS_REQUIRE_AUTH=true PYTHONPATH=. uvicorn \
      scripts.buggy_blue_miner:app --port 8093

Then one live round with Blue UID 1 pointed at this miner and Red
UID 2 at the honest miner (plain URLs, no markdown):

  SAMEROWS_DRY_RUN=false PYTHONPATH=. python \
      scripts/run_live_round.py --round-id live006 \
      --blue 1@http://127.0.0.1:8093 --red 2@http://127.0.0.1:8091 \
      --discover --live --state validator_state_live006.json \
      --ledger validator_ledger_live006.json \
      --receipts receipts_live006

Expected: Blue slashed into coldkey debt, Red earns bounty,
mechid 1 weights non-zero burn-sink (e.g. {2: 0.16, 0: 0.84}).
Operator PC only, after weights rate limit, on Alex's word.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI
from pydantic import BaseModel

from samerows.red_engine import find_counterexample
from samerows.sandbox import commit_hash
from samerows.tasks import BUGGY_REWRITE

app = FastAPI(title="SameRows buggy Blue miner (live006)")
if os.environ.get("SAMEROWS_REQUIRE_AUTH", "").lower() in ("1", "true"):
    from neurons.auth import add_auth_middleware, sr25519_verifier
    add_auth_middleware(app, sr25519_verifier)

_commits: dict[str, dict] = {}


class BlueCommitTask(BaseModel):
    uid: int
    round_id: str
    original_sql: str = ""
    ddl: list[str] = []
    allowed_tables: list[str] = []


class RedCommitTask(BaseModel):
    uid: int
    round_id: str
    original_sql: str
    target_sql: str
    ddl: list[str]
    allowed_tables: list[str]
    target_canonical_hash: str


class RevealTask(BaseModel):
    uid: int
    round_id: str
    role: str


def _store(role, uid, round_id, payload_obj):
    payload = json.dumps(payload_obj, sort_keys=True)
    salt = secrets.token_hex(16)
    digest = commit_hash(uid, salt, payload)
    _commits[f"{role}:{round_id}:{uid}"] = {
        "salt": salt, "payload": payload, "digest": digest}
    return {"commit_hash": digest, "uid": uid, "role": role}


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "samerows-buggy-blue",
            "warning": "deliberately buggy, live006 only"}


@app.post("/blue/commit")
def blue_commit(task: BlueCommitTask) -> dict:
    return _store("blue", task.uid, task.round_id,
                  {"rewrite_sql": BUGGY_REWRITE})


@app.post("/red/commit")
def red_commit(task: RedCommitTask) -> dict:
    result = find_counterexample(task.original_sql, task.target_sql,
                                 list(task.ddl), task.allowed_tables)
    rows = result["rows_by_table"] if result else {}
    stored = _store("red", task.uid, task.round_id, {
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
