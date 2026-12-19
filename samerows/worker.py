"""Disposable DuckDB worker. One query per process so a timeout can kill it.

Reads JSON on stdin: {"setup": [sql, ...], "sql": "...", "row_cap": 10000}
Writes JSON on stdout: {"rows": [[typed-value, ...], ...], "logical_work": int}
Typed values are [type_tag, value] so 1, 1.0, True and "1" never compare equal.
"""
from __future__ import annotations

import datetime
import decimal
import json
import sys

import duckdb

SKIP_OPERATORS = {"RESULT_COLLECTOR", "EXPLAIN_ANALYZE"}


def encode(value):
    if value is None:
        return ["null", None]
    if isinstance(value, bool):
        return ["bool", value]
    if isinstance(value, int):
        return ["int", value]
    if isinstance(value, float):
        return ["float", repr(value)]
    if isinstance(value, decimal.Decimal):
        return ["decimal", str(value)]
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return [type(value).__name__, value.isoformat()]
    if isinstance(value, (bytes, bytearray)):
        return ["bytes", bytes(value).hex()]
    return [type(value).__name__, str(value)]


def logical_work(profile: dict) -> int:
    """Sum intermediate rows over the operator tree, collectors excluded."""
    total = 0
    stack = list(profile.get("operator", []))
    while stack:
        node = stack.pop()
        if node.get("type") not in SKIP_OPERATORS:
            total += int(node.get("intermediate_rows", 0) or 0)
        stack.extend(node.get("children", []))
    return total


def main() -> int:
    request = json.load(sys.stdin)
    row_cap = int(request.get("row_cap", 10000))
    con = duckdb.connect(
        ":memory:",
        config={
            "threads": "1",
            "memory_limit": "256MB",
            "enable_external_access": "false",
        },
    )
    try:
        for stmt in request["setup"]:
            con.execute(stmt)
        cursor = con.execute(request["sql"])
        rows = cursor.fetchmany(row_cap + 1)
        if len(rows) > row_cap:
            print(json.dumps({"error": "row_cap_exceeded"}))
            return 0
        explain = con.execute(
            f"EXPLAIN (ANALYZE, FORMAT JSON) {request['sql']}"
        ).fetchall()
        profile = json.loads(explain[0][1])
        print(
            json.dumps(
                {
                    "rows": [[encode(v) for v in row] for row in rows],
                    "logical_work": logical_work(profile),
                }
            )
        )
        return 0
    except Exception as exc:  # reported to validator, never raised across process
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"[:500]}))
        return 0
    finally:
        con.close()


if __name__ == "__main__":
    raise SystemExit(main())
