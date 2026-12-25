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
import resource
import signal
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


def _as_count(value) -> int | None:
    """Numeric profile value as int, or None when absent/unusable.

    Booleans are rejected (bool is an int subclass); strings of digits
    with thousands separators are accepted for extra_info values.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "")
        if cleaned.isdigit():
            return int(cleaned)
    return None


def _extra_info_cardinality(node: dict) -> int:
    """Last-resort cardinality from extra_info, 0 when unavailable.

    Only consulted when a node carries no measured row count at all,
    so DuckDB 2.0.1 numbers (intermediate_rows present) never change
    and an estimate never outranks a measurement. extra_info is a
    dict in 1.4/2.0 JSON profiles ({"Estimated Cardinality": "5"});
    older/text shapes carry "Cardinality: 5" lines.
    """
    extra = node.get("extra_info")
    if isinstance(extra, dict):
        for key in ("Cardinality", "Estimated Cardinality"):
            count = _as_count(extra.get(key))
            if count is not None:
                return count
    elif isinstance(extra, str):
        match = re.search(r"(?m)^\s*(?:Estimated\s+)?Cardinality\s*:\s*([\d,]+)",
                          extra)
        if match:
            return _as_count(match.group(1)) or 0
    return 0


def _node_work(node: dict) -> int:
    """Measured work for one operator node across DuckDB versions.

    Output rows, first measured key present wins: intermediate_rows
    (2.0), operator_cardinality (1.4), then generic cardinality/rows.
    Scan input charges max(rows_scanned, operator_rows_scanned) so a
    scan filtering a million rows to one is not falsely cheap
    (Layer 3 metric). Node charge is max(output, scanned); the two
    are never summed, and cumulative_* rollups are never read (they
    would double-count children). extra_info cardinality is only a
    fallback when no measured key exists on the node.
    """
    output = None
    for key in ("intermediate_rows", "operator_cardinality",
                "cardinality", "rows"):
        output = _as_count(node.get(key))
        if output is not None:
            break
    scanned = None
    for key in ("rows_scanned", "operator_rows_scanned"):
        value = _as_count(node.get(key))
        if value is not None:
            scanned = value if scanned is None else max(scanned, value)
    if output is None and scanned is None:
        return _extra_info_cardinality(node)
    return max(output or 0, scanned or 0)


def logical_work(profile: dict) -> int:
    """Sum operator work over the tree, collectors excluded.

    Layer 3 metric change (19 Dec 2026): a table scan that filters a
    million rows down to one previously counted only its post-filter
    intermediate_rows, so it looked falsely cheap. DuckDB 2.0.1's JSON
    profile carries rows_scanned on TABLE_SCAN nodes (verified present
    and repeat-deterministic); a node now counts
    max(intermediate_rows, rows_scanned / operator_rows_scanned), so
    scan input is charged once and downstream operators still count
    their own intermediate rows. Benchmark numbers changed with this
    metric and are reported as measured, not carried over.

    DuckDB 1.4 fallback (19 Dec 2026): the 2.0.1 wheel dies with
    Illegal instruction on the operator PC's CPU, while 1.4.1 runs.
    Its profile has no top-level "operator" list (the root node
    itself carries children), names the type operator_type, and
    reports operator_cardinality / operator_rows_scanned instead of
    intermediate_rows / rows_scanned (key-for-key equivalent on a
    simple join profile). Optimizer plan shapes still differ between
    versions, so absolute work can differ: demo original is 33001
    under 1.4.1 vs 26735 under 2.0.1, good rewrite 16000 under both.
    Validators must pin one DuckDB version per round.
    requirements.txt still pins duckdb==2.0.1 for CI; 1.4.1 is a
    local-PC fallback.
    """
    if isinstance(profile, list):
        stack = list(profile)
    elif isinstance(profile, dict) and isinstance(profile.get("operator"), list):
        stack = list(profile["operator"])
    elif isinstance(profile, dict):
        # 1.4 shape: root node (unnamed wrapper) with children.
        stack = [profile]
    else:
        return 0
    total = 0
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        op_type = str(node.get("type") or node.get("operator_type")
                      or node.get("name") or "").strip().upper()
        if op_type not in SKIP_OPERATORS:
            total += _node_work(node)
        children = node.get("children")
        if isinstance(children, list):
            stack.extend(children)
    return total


def _apply_rlimits() -> None:
    """Best-effort POSIX caps inside the disposable worker.

    NOFILE 256 stops descriptor exhaustion. FSIZE 0 hard-blocks any
    regular-file write at the kernel level (temp spill, stray output
    files); SIGXFSZ is ignored so the write fails with EFBIG instead
    of killing the worker, and stdout pipes are unaffected. CPU caps
    runaway compute inside the parent's wall-clock timeout.
    RLIMIT_NPROC is deliberately NOT used: on Linux it counts every
    process/thread of the OS user, so a low cap breaks workers on a
    busy workstation (browser, IDE, parallel validators).
    Failures are ignored: limits are defence in depth on top of the
    process timeout, never a reason to fail a valid query.
    """
    try:
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    except (ValueError, OSError, AttributeError):
        pass
    for res, cap in ((resource.RLIMIT_NOFILE, 256),
                     (resource.RLIMIT_FSIZE, 0),
                     (resource.RLIMIT_CPU, 10)):
        try:
            soft, hard = resource.getrlimit(res)
            new_soft = cap if hard == resource.RLIM_INFINITY else min(cap, hard)
            if soft == resource.RLIM_INFINITY or soft > new_soft:
                resource.setrlimit(res, (new_soft, hard))
        except (ValueError, OSError):
            pass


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
    _apply_rlimits()
    request = json.load(sys.stdin)
    row_cap = int(request.get("row_cap", 10000))
    con = duckdb.connect(
        ":memory:",
        config={
            "threads": "1",
            "memory_limit": "256MB",
            "enable_external_access": "false",
            # No temp spill: a query that cannot fit in RAM fails
            # instead of writing gigabytes to /tmp.
            "max_temp_directory_size": "0B",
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
                    "duckdb_version": duckdb.__version__,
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
