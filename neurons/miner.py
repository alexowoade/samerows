"""Blue/Red miner service (local only, no chain calls).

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

from fastapi import FastAPI
from pydantic import BaseModel

from samerows.red_engine import candidate_databases, find_counterexample, parse_ddl
from samerows.sandbox import evaluate_rewrite, original_work
from samerows.transforms import candidates, rewrite

app = FastAPI(title="SameRows miner", version="0.3.0")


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
            "chain": "finney_testnet", "netuid": 746}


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
    for _pattern, rows in candidate_databases(schema)[:14]:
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
        return {"rows_by_table": {}, "pattern": None, "verified": False}
    return result
