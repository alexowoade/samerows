"""Validator service (local only, no chain calls).

Runs samerows.mechanism.score_round over submitted Blue/Red payloads and
returns receipts, raw scores, debt-adjusted scores, weights and the
updated reward debt ledger. Setting weights on chain goes through
neurons.chain.ChainAdapter, which is an honest stub until the Bittensor
v11 SDK surface is verified.
Run: uvicorn neurons.validator:app --port 8092
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from neurons.chain import ChainAdapter
from samerows.ledger import RewardDebtLedger
from samerows.mechanism import BlueSubmission, RedSubmission, score_round

app = FastAPI(title="SameRows validator", version="0.2.0")
chain = ChainAdapter(network="test", netuid=None)


class BluePayload(BaseModel):
    uid: int
    sql: str
    commit_order: int


class RedPayload(BaseModel):
    uid: int
    target_canonical_hash: str
    rows_by_table: dict[str, list[list]]
    commit_order: int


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
            "chain": "not_connected", "netuid": None}


@app.post("/round/score")
def score(payload: RoundPayload) -> dict:
    ledger = RewardDebtLedger.from_dict(payload.debt)
    result = score_round(
        payload.original_sql,
        payload.ddl,
        payload.hidden_databases,
        [BlueSubmission(b.uid, b.sql, b.commit_order) for b in payload.blues],
        [RedSubmission(r.uid, r.target_canonical_hash, r.rows_by_table,
                       r.commit_order) for r in payload.reds],
        {t.lower() for t in payload.allowed_tables},
        standing_best_work=payload.standing_best_work,
        ledger=ledger,
    )
    return {
        "receipts": result.receipts,
        "scores": {str(k): v for k, v in result.scores.items()},
        "adjusted_scores": {str(k): v for k, v in result.adjusted_scores.items()},
        "weights": {str(k): v for k, v in result.weights.items()},
        "blue_weights_mechid_0": {str(k): v for k, v in result.blue_weights.items()},
        "red_weights_mechid_1": {str(k): v for k, v in result.red_weights.items()},
        "debt": result.debt,
    }


class WeightsPayload(BaseModel):
    weights: dict[str, float]
    mechid: int = 0


@app.post("/chain/set-weights")
def set_weights(payload: WeightsPayload):
    try:
        chain.set_weights({int(k): v for k, v in payload.weights.items()},
                          mechid=payload.mechid)
    except NotImplementedError as exc:
        return JSONResponse(status_code=501, content={"error": str(exc)})
    return {"status": "submitted"}
