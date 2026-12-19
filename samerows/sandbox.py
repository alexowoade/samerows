"""Allowlist SQL validation, canonical hashing and timed sandbox evaluation.

Design rules (see docs/INCENTIVE_DESIGN.md):
- Allowlist, never blocklist: only validator-owned tables and approved
  deterministic functions may appear in a candidate rewrite.
- Exact comparison: values compare with their types, no float rounding.
- Every candidate runs in a disposable worker process with a hard timeout.
- Logical work is DuckDB intermediate rows on pinned versions, threads=1.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

MAX_SQL_CHARS = 20000
ALLOWED_FUNCTIONS = {
    # Aggregates and deterministic scalar functions
    "COUNT", "SUM", "AVG", "MIN", "MAX", "COALESCE", "NULLIF", "ABS",
    "ROUND", "LENGTH", "LOWER", "UPPER", "CAST", "EXTRACT", "CASE", "IF",
    "SUBSTRING", "TRIM", "DATE_TRUNC", "YEAR", "MONTH", "DAY",
    # sqlglot models operators and predicates as Func subclasses too
    "AND", "OR", "NOT", "EQ", "NEQ", "GT", "LT", "GTE", "LTE", "IS",
    "IN", "LIKE", "ILIKE", "BETWEEN", "ADD", "SUB", "MUL", "DIV", "MOD",
    "NEG", "DPIPE", "EXISTS", "DISTINCT", "ALL", "ANY",
}
FORBIDDEN_NODES = (
    exp.Command, exp.Create, exp.Drop, exp.Insert, exp.Update, exp.Delete,
    exp.Alter, exp.Copy, exp.Pragma, exp.Set, exp.Anonymous, exp.Into,
)


@dataclass(frozen=True)
class EvalResult:
    valid: bool
    reason: str
    logical_work: int = 0
    canonical_hash: str = ""
    rows: tuple = field(default=(), compare=False)


def _cte_names(tree) -> set[str]:
    return {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE) if cte.alias_or_name}


def validate_sql(sql: str, allowed_tables: set[str]) -> tuple[bool, str]:
    if len(sql) > MAX_SQL_CHARS:
        return False, "sql_too_long"
    try:
        statements = sqlglot.parse(sql, read="duckdb")
    except Exception as exc:
        return False, f"parse_error: {exc}"[:200]
    if len(statements) != 1 or statements[0] is None:
        return False, "must_be_single_statement"
    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.Union)):
        return False, f"forbidden_root_node: {type(tree).__name__}"
    allowed = {t.lower() for t in allowed_tables} | _cte_names(tree)
    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            return False, f"forbidden_ast_node: {type(node).__name__}"
        if isinstance(node, exp.Table):
            # Table functions (read_csv, range, ...) have a non-identifier body.
            if not isinstance(node.this, exp.Identifier):
                return False, "table_functions_forbidden"
            if node.name.lower() not in allowed:
                return False, f"table_not_allowed: {node.name.lower()}"
        if isinstance(node, exp.Func):
            name = (node.sql_name() or "").upper()
            if name not in ALLOWED_FUNCTIONS:
                return False, f"function_not_allowed: {name or type(node).__name__}"
    # LIMIT without ORDER BY has no defined result set to be equivalent to.
    for select in tree.find_all(exp.Select):
        if select.args.get("limit") is not None and select.args.get("order") is None:
            if select is tree or isinstance(tree, exp.Union):
                return False, "limit_without_order_by"
    return True, "ok"


def canonical_hash(sql: str) -> str:
    """Hash after stripping table/output aliases. Cosmetic clones collapse;
    this is a dedup aid, not a Sybil proof on its own."""
    tree = sqlglot.parse_one(sql, read="duckdb")
    alias_map: dict[str, str] = {}
    for alias in tree.find_all(exp.TableAlias):
        old = alias.name
        if old and old not in alias_map:
            alias_map[old] = f"_a{len(alias_map) + 1}"
        if old:
            alias.set("this", exp.to_identifier(alias_map[old]))
    for col in tree.find_all(exp.Column):
        if col.table in alias_map:
            col.set("table", exp.to_identifier(alias_map[col.table]))
    for alias in tree.find_all(exp.Alias):
        if not isinstance(alias.parent, exp.Table):
            alias.set("alias", None)
    normalized = tree.sql(dialect="duckdb", normalize=True, comments=False)
    return hashlib.sha256(normalized.encode()).hexdigest()


def commit_hash(uid: int, salt: str, payload: str) -> str:
    return hashlib.sha256(f"{uid}:{salt}:{payload}".encode()).hexdigest()


def run_query(setup: list[str], sql: str, timeout_s: float = 2.0,
              rows_by_table: dict | None = None,
              allowed_tables: set[str] | None = None) -> dict:
    """Run one query in a disposable worker. Returns rows + schema +
    logical work, or {"error": ...} including on timeout. Counterexample
    rows travel structurally in rows_by_table, never as SQL text."""
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "samerows.worker"],
            input=json.dumps({
                "setup": setup, "sql": sql,
                "rows_by_table": rows_by_table or {},
                "allowed_tables": sorted(allowed_tables or []),
            }),
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return {"error": "timeout"}
    if proc.returncode != 0 or not proc.stdout.strip():
        return {"error": f"worker_failed: {proc.stderr.strip()[:300]}"}
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _rows_equal(original_rows, candidate_rows, ordered: bool) -> bool:
    orig = [tuple(tuple(cell) for cell in row) for row in original_rows]
    cand = [tuple(tuple(cell) for cell in row) for row in candidate_rows]
    if ordered:
        return orig == cand
    return Counter(orig) == Counter(cand)


def evaluate_rewrite(
    original_sql: str,
    candidate_sql: str,
    databases: list[list[str]],
    allowed_tables: set[str],
    timeout_s: float = 2.0,
) -> EvalResult:
    ok, reason = validate_sql(candidate_sql, allowed_tables)
    if not ok:
        return EvalResult(valid=False, reason=reason)
    digest = canonical_hash(candidate_sql)
    original_tree = sqlglot.parse_one(original_sql, read="duckdb")
    ordered = original_tree.args.get("order") is not None
    total_work = 0
    last_rows: tuple = ()
    for idx, setup in enumerate(databases):
        orig = run_query(setup, original_sql, timeout_s)
        cand = run_query(setup, candidate_sql, timeout_s)
        if "error" in orig:
            return EvalResult(False, f"original_error_db_{idx}: {orig['error']}", canonical_hash=digest)
        if "error" in cand:
            return EvalResult(False, f"candidate_error_db_{idx}: {cand['error']}", canonical_hash=digest)
        if orig.get("schema") != cand.get("schema"):
            return EvalResult(False, f"schema_mismatch_db_{idx}", canonical_hash=digest)
        if not _rows_equal(orig["rows"], cand["rows"], ordered):
            return EvalResult(False, f"result_mismatch_db_{idx}", canonical_hash=digest)
        total_work += int(cand["logical_work"])
        last_rows = tuple(tuple(tuple(c) for c in row) for row in cand["rows"])
    return EvalResult(True, "ok", logical_work=total_work, canonical_hash=digest, rows=last_rows)


def original_work(
    original_sql: str, databases: list[list[str]], timeout_s: float = 2.0
) -> int:
    total = 0
    for setup in databases:
        result = run_query(setup, original_sql, timeout_s)
        if "error" in result:
            raise ValueError(f"original query failed: {result['error']}")
        total += int(result["logical_work"])
    return total


def check_counterexample(
    original_sql: str,
    candidate_sql: str,
    setup: list[str],
    allowed_tables: set[str],
    timeout_s: float = 2.0,
    rows_by_table: dict | None = None,
) -> tuple[bool, str]:
    """True only if the candidate is valid SQL and returns different rows
    than the original on this database. Schema-constraint validity of the
    setup itself is enforced by the validator building it from declared DDL
    plus Red-supplied rows (see mechanism.py)."""
    ok, reason = validate_sql(candidate_sql, allowed_tables)
    if not ok:
        return False, reason
    original_tree = sqlglot.parse_one(original_sql, read="duckdb")
    ordered = original_tree.args.get("order") is not None
    orig = run_query(setup, original_sql, timeout_s,
                     rows_by_table=rows_by_table, allowed_tables=allowed_tables)
    cand = run_query(setup, candidate_sql, timeout_s,
                     rows_by_table=rows_by_table, allowed_tables=allowed_tables)
    if "error" in orig:
        return False, f"original_error: {orig['error']}"
    if "error" in cand:
        return True, f"candidate_error: {cand['error']}"
    if orig.get("schema") != cand.get("schema"):
        return True, "schema_differ"
    if _rows_equal(orig["rows"], cand["rows"], ordered):
        return False, "rows_match_not_a_counterexample"
    return True, "rows_differ"
