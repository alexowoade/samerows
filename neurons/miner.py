"""Blue/Red miner service (local only, no chain calls).

Blue: rule-engine rewrite with honest echo fallback.
Red: known break-pattern counterexamples, verified locally before return.
Run: uvicorn neurons.miner:app --port 8091
"""
from __future__ import annotations

import sqlglot
from fastapi import FastAPI
from pydantic import BaseModel
from sqlglot import exp

from samerows.sandbox import check_counterexample
from samerows.transforms import rewrite

app = FastAPI(title="SameRows miner", version="0.2.0")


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
    return {"status": "ok", "service": "samerows-miner", "chain": "not_connected"}


@app.post("/blue/rewrite")
def blue_rewrite(task: BlueTask) -> dict:
    return rewrite(task.original_sql)


def _has_inner_join(sql: str) -> bool:
    tree = sqlglot.parse_one(sql, read="duckdb")
    if tree is None:
        return False
    for join in tree.find_all(exp.Join):
        if not join.args.get("side") and not join.args.get("method"):
            return True
    return False


def _original_keeps_empty_side(sql: str) -> bool:
    tree = sqlglot.parse_one(sql, read="duckdb")
    if tree is None:
        return False
    for join in tree.find_all(exp.Join):
        if (join.args.get("side") or "").upper() == "LEFT":
            return True
    # Correlated scalar subquery over the child table also keeps parents
    # with no children (they get NULL / 0 aggregates).
    return len(list(tree.find_all(exp.Subquery))) > 0


@app.post("/red/counterexample")
def red_counterexample(task: RedTask) -> dict:
    """Known pattern: target inner-joins away parents with no children,
    while the original keeps them. Demo schema rows are proposed, then
    verified with the real sandbox before anything is returned."""
    allowed = {t.lower() for t in task.allowed_tables}
    empty = {"rows_by_table": {}, "pattern": None, "verified": False}
    if not ({"customers", "orders"} <= allowed):
        return empty
    if not _has_inner_join(task.target_sql):
        return empty
    if not _original_keeps_empty_side(task.original_sql):
        return empty
    rows = {"customers": [[1, "region_x"]], "orders": []}
    setup = list(task.ddl) + ["INSERT INTO customers VALUES (1, 'region_x')"]
    is_break, _reason = check_counterexample(
        task.original_sql, task.target_sql, setup, allowed
    )
    if not is_break:
        return empty
    return {
        "rows_by_table": rows,
        "pattern": "inner_join_drops_empty_side",
        "verified": True,
    }
