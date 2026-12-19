"""Disposable DuckDB worker. One query per process so a timeout can kill it.

Reads JSON on stdin: {"setup": [ddl, ...], "sql": "...", "row_cap": 10000,
  "rows_by_table": {table: [[value, ...], ...]}, "allowed_tables": [table]}
Writes JSON on stdout: {"rows": [[typed-value, ...], ...],
  "schema": [[column_name, sql_type], ...], "logical_work": int}
Red counterexample rows arrive structurally, never as SQL text: table names
are checked against allowed_tables, column counts against the live schema,
values reject NaN/Inf, and inserts are parameterized executemany.
Typed values are [type_tag, value] so 1, 1.0, True and "1" never compare equal.
"""
from __future__ import annotations

import datetime
import decimal
import json
import math
import re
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
        if math.isnan(value):
            return ["float", "nan"]
        if math.isinf(value):
            return ["float", "inf" if value > 0 else "-inf"]
        # SQL treats -0.0 and 0.0 identically; canonicalize before encoding.
        return ["float", repr(0.0 if value == 0.0 else value)]
    if isinstance(value, decimal.Decimal):
        if value.is_nan():
            return ["decimal", "nan"]
        if value.is_infinite():
            return ["decimal", "inf" if value > 0 else "-inf"]
        return ["decimal", str(decimal.Decimal(0) if value == 0 else value.normalize())]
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


_TABLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def load_rows(con, rows_by_table, allowed_tables) -> None:
    """Insert untrusted Red rows without building SQL from their content.

    The only interpolated text is a table identifier that passed both the
    allowlist and a strict identifier regex, plus '?' placeholders whose
    count comes from the live schema. Values go through executemany.
    """
    allowed = {str(t).lower() for t in (allowed_tables or [])}
    if not isinstance(rows_by_table, dict):
        raise ValueError("rows_by_table_not_object")
    for table, rows in rows_by_table.items():
        name = str(table).lower()
        if name not in allowed or not _TABLE_RE.match(name):
            raise ValueError(f"counterexample_table_not_allowed: {table}")
        if not isinstance(rows, list):
            raise ValueError(f"counterexample_rows_not_list: {name}")
        columns = con.execute(f'DESCRIBE "{name}"').fetchall()
        ncols = len(columns)
        clean = []
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) != ncols:
                raise ValueError(
                    f"counterexample_column_count: {name} expects {ncols}")
            for value in row:
                if isinstance(value, float) and not math.isfinite(value):
                    raise ValueError("counterexample_non_finite_value")
                if isinstance(value, str) and value.strip().lower() in {
                        "nan", "inf", "+inf", "-inf", "infinity", "-infinity"}:
                    raise ValueError("counterexample_non_finite_value")
                if not (value is None or isinstance(
                        value, (bool, int, float, str))):
                    raise ValueError("counterexample_value_type_not_allowed")
            clean.append(list(row))
        if clean:
            placeholders = ", ".join("?" * ncols)
            con.executemany(
                f'INSERT INTO "{name}" VALUES ({placeholders})', clean)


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
        if request.get("rows_by_table"):
            load_rows(con, request["rows_by_table"],
                      request.get("allowed_tables"))
        cursor = con.execute(request["sql"])
        # Capture schema now: the EXPLAIN below reuses this connection and
        # would overwrite cursor.description.
        schema = [[str(d[0]), str(d[1])]
                  for d in (cursor.description or [])]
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
                    "schema": schema,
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
