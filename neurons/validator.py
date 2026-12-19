"""Validator service for SameRows NetUID 746 (Finney testnet, live).

Runs samerows.mechanism.score_round over submitted Blue/Red payloads and
returns receipts, separate Blue/Red scores, debt-adjusted scores, capped
dual-mechanism weights with burn-UID remainder, the standing-best ratchet
and the updated coldkey-keyed reward debt ledger. Chain weight setting
goes through ChainAdapter, dry-run unless explicitly disabled.
Run: uvicorn neurons.validator:app --port 8092
"""
from __future__ import annotations

import os

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from neurons.chain import ChainAdapter
from samerows.ledger import RewardDebtLedger
from samerows.mechanism import BlueSubmission, RedSubmission, score_round

app = FastAPI(title="SameRows validator", version="0.2.0")
chain = ChainAdapter(network=os.environ.get("SAMEROWS_NETWORK", "test"),
                     netuid=int(os.environ.get("SAMEROWS_NETUID", "746")))


class BluePayload(BaseModel):
    uid: int
    sql: str
    commit_order: int
    coldkey: str = ""


class RedPayload(BaseModel):
    uid: int
    target_canonical_hash: str
    rows_by_table: dict[str, list[list]]
    commit_order: int
    coldkey: str = ""


class RoundPayload(BaseModel):
    original_sql: str
    ddl: list[str]
    hidden_databases: list[list[str]]
    blues: list[BluePayload] = []
    reds: list[RedPayload] = []
    allowed_tables: list[str]
    standing_best_work: int | None = None
    debt: dict[str, float] = {}


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "samerows-validator",
            "chain": "finney_testnet_dry_run", "netuid": chain.netuid}


@app.post("/round/score")
def score(payload: RoundPayload) -> dict:
    ledger = RewardDebtLedger.from_dict(payload.debt)
    result = score_round(
        payload.original_sql,
        payload.ddl,
        payload.hidden_databases,
        [BlueSubmission(b.uid, b.sql, b.commit_order, b.coldkey) for b in payload.blues],
        [RedSubmission(r.uid, r.target_canonical_hash, r.rows_by_table,
                       r.commit_order, r.coldkey) for r in payload.reds],
        {t.lower() for t in payload.allowed_tables},
        standing_best_work=payload.standing_best_work,
        ledger=ledger,
    )
    return {
        "receipts": result.receipts,
        "scores": {str(k): v for k, v in result.scores.items()},
        "blue_scores": {str(k): v for k, v in result.blue_scores.items()},
        "red_scores": {str(k): v for k, v in result.red_scores.items()},
        "new_standing_best_work": result.new_standing_best_work,
        "adjusted_scores": {str(k): v for k, v in result.adjusted_scores.items()},
        "weights": {str(k): v for k, v in result.weights.items()},
        "blue_weights_mechid_0": {str(k): v for k, v in result.blue_weights.items()},
        "red_weights_mechid_1": {str(k): v for k, v in result.red_weights.items()},
        "debt": result.debt,
    }


class WeightsPayload(BaseModel):
    weights: dict[str, float]
    mechid: int = 0
    dry_run: bool = True


@app.post("/chain/set-weights")
def set_weights(payload: WeightsPayload):
    try:
        outcome = chain.set_weights(
            {int(k): v for k, v in payload.weights.items()},
            mechid=payload.mechid, dry_run=payload.dry_run)
    except (NotImplementedError, PermissionError) as exc:
        return JSONResponse(status_code=501, content={"error": str(exc)})
    return {"status": "dry_run" if outcome.get("dry_run") else "submitted",
            "result": {str(k): v for k, v in outcome.items()}}
