"""Allowlist SQL validation, canonical hashing and timed sandbox evaluation.

Design rules (see docs/INCENTIVE_DESIGN.md):
- Allowlist, never blocklist: only validator-owned tables and approved
  deterministic functions may appear in a candidate rewrite.
- Typed comparison: values compare with their types; float cells
  allow 1e-9 relative tolerance (AVG rounding), all else exact.
- Every candidate runs in a disposable worker process with a hard timeout.
- Logical work is DuckDB intermediate rows on pinned versions, threads=1.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from importlib import metadata as _metadata
from collections import Counter
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.simplify import simplify

# One DuckDB version per round, enforced, not assumed. Logical work
# differs between versions (optimizer plan shapes), so a validator on
# any other version must refuse rather than silently score with
# different numbers. Default matches requirements.txt / published
# benchmark; an operator whose machine cannot run it (2.0.1 wheel
# dies with Illegal instruction on the operator PC) pins the version
# that runs there via SAMEROWS_PINNED_DUCKDB_VERSION=1.4.1, and that
# pin lands in every receipt and config hash. Numbers from different
# pins are never mixed.
DEFAULT_PINNED_DUCKDB_VERSION = "2.0.1"
PINNED_DUCKDB_ENV = "SAMEROWS_PINNED_DUCKDB_VERSION"


def pinned_duckdb_version() -> str:
    return os.environ.get(PINNED_DUCKDB_ENV,
                          DEFAULT_PINNED_DUCKDB_VERSION).strip()


def duckdb_version() -> str | None:
    """Installed DuckDB version from package metadata.

    Metadata only: importing duckdb in the parent could crash a
    machine where the wheel's native code is unsupported; the worker
    subprocess is where DuckDB actually runs.
    """
    try:
        return _metadata.version("duckdb")
    except _metadata.PackageNotFoundError:
        return None


def duckdb_pin_error() -> str | None:
    """None when installed == pinned, else a stable reason code."""
    installed = duckdb_version()
    pinned = pinned_duckdb_version()
    if installed != pinned:
        return (f"duckdb_version_mismatch: installed {installed} "
                f"!= pinned {pinned} (set {PINNED_DUCKDB_ENV} to the "
                f"version this validator runs, and regenerate "
                f"benchmark numbers under that pin)")
    return None


MAX_SQL_CHARS = 20000
MAX_VALUES_ROWS = 20
MAX_IN_LIST = 100
WINDOW_FUNCTIONS = {"ROW_NUMBER", "RANK", "DENSE_RANK", "LAG", "LEAD",
                    "SUM", "COUNT"}
# Ranking / offset windows are meaningless without a window ORDER BY:
# row order inside the partition would be implementation-defined.
WINDOW_NEEDS_ORDER = {"ROW_NUMBER", "RANK", "DENSE_RANK", "LAG", "LEAD"}
ALLOWED_FUNCTIONS = {
    # Aggregates and deterministic scalar functions
    "COUNT", "SUM", "AVG", "MIN", "MAX", "COALESCE", "NULLIF", "ABS",
    "ROUND", "LENGTH", "LOWER", "UPPER", "CAST", "EXTRACT", "CASE", "IF",
    "SUBSTRING", "TRIM", "DATE_TRUNC", "YEAR", "MONTH", "DAY",
    # sqlglot models operators and predicates as Func subclasses too
    "AND", "OR", "NOT", "EQ", "NEQ", "GT", "LT", "GTE", "LTE", "IS",
    "IN", "LIKE", "ILIKE", "BETWEEN", "ADD", "SUB", "MUL", "DIV", "MOD",
    "NEG", "DPIPE", "EXISTS", "DISTINCT", "ALL", "ANY",
    # Deterministic window functions (order checked separately below)
    "ROW_NUMBER", "RANK", "DENSE_RANK", "LAG", "LEAD",
}
FORBIDDEN_NODES = (
    exp.Command, exp.Create, exp.Drop, exp.Insert, exp.Update, exp.Delete,
    exp.Alter, exp.Copy, exp.Pragma, exp.Set, exp.Anonymous, exp.Into,
    # TABLESAMPLE / USING SAMPLE: nondeterministic row subset, never a
    # valid equivalent rewrite (sqlglot parses both to TableSample).
    exp.TableSample,
)


@dataclass(frozen=True)
class EvalResult:
    valid: bool
    reason: str
    logical_work: int = 0
    canonical_hash: str = ""
    rows: tuple = field(default=(), compare=False)
    duckdb_version: str | None = None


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
    if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect,
                             exp.Except)):
        return False, f"forbidden_root_node: {type(tree).__name__}"
    allowed = {t.lower() for t in allowed_tables} | _cte_names(tree)
    # Recursive CTEs are a timeout-evasion vector: a rewrite can stay
    # cheap on hidden databases and recurse forever only on Red's
    # counterexample rows, escaping the slash via candidate timeout.
    # No legitimate equivalence rewrite needs recursion here.
    for node in tree.walk():
        if isinstance(node, exp.With) and node.args.get("recursive"):
            return False, "recursive_cte_forbidden"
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
        if isinstance(node, exp.Values):
            # Literal row construction is a hardcoding / cartesian-DoS
            # vector; a small lookup table is the only honest use.
            if len(node.expressions) > MAX_VALUES_ROWS:
                return False, "values_literal_cap_exceeded"
        if isinstance(node, exp.In) and len(node.expressions) > MAX_IN_LIST:
            return False, "in_list_cap_exceeded"
        if isinstance(node, exp.Window):
            inner = node.this
            name = (inner.sql_name() or "").upper() \
                if isinstance(inner, exp.Func) else ""
            if name not in WINDOW_FUNCTIONS:
                return False, f"window_function_not_allowed: {name}"
            if name in WINDOW_NEEDS_ORDER and node.args.get("order") is None:
                return False, f"window_without_order_by: {name}"
            if node.args.get("spec") is not None \
                    and node.args.get("order") is None:
                return False, f"window_frame_without_order_by: {name}"
    # LIMIT without ORDER BY has no defined result set to be equivalent
    # to, at any nesting level: top level, subquery, CTE, set operation.
    for node in tree.walk():
        if isinstance(node, (exp.Select, exp.Union, exp.Intersect,
                             exp.Except)):
            if node.args.get("limit") is not None \
                    and node.args.get("order") is None:
                return False, "limit_without_order_by"
    return True, "ok"


def _is_trivial_star_select(node) -> bool:
    """SELECT * FROM (<query>) / SELECT * FROM cte with nothing else."""
    if not isinstance(node, exp.Select):
        return False
    if len(node.expressions) != 1 \
            or not isinstance(node.expressions[0], exp.Star):
        return False
    blocking = ("where", "group", "order", "limit", "joins", "distinct",
                "having", "qualify")
    return all(node.args.get(k) is None for k in blocking)


def _unwrap_trivial(tree):
    """Peel SELECT * FROM (...) and single-use CTE star wrappers."""
    for _ in range(10):
        if _is_trivial_star_select(tree):
            from_ = tree.args.get("from_")
            inner = from_.this if from_ else None
            if isinstance(inner, exp.Subquery):
                tree = inner.this
                continue
            with_ = tree.args.get("with_")
            if with_ and isinstance(inner, exp.Table):
                ctes = with_.expressions
                if len(ctes) == 1 and \
                        ctes[0].alias_or_name.lower() == inner.name.lower():
                    tree = ctes[0].this
                    continue
        return tree
    return tree


def _sort_commutative(node):
    """Sort operands of commutative operators so a=b / b=a, reordered
    AND/OR clauses and x+y / y+x hash identically. AND/OR flatten
    (boolean associativity is exact); Add/Mul only swap children so
    float association shape is preserved."""
    if isinstance(node, (exp.And, exp.Or)):
        parts = []

        def collect(n):
            if type(n) is type(node):
                collect(n.this)
                collect(n.expression)
            else:
                parts.append(_sort_commutative(n))

        collect(node)
        parts.sort(key=lambda p: p.sql(dialect="duckdb", normalize=True))
        out = parts[0]
        for part in parts[1:]:
            out = type(node)(this=out, expression=part)
        return out
    for key, value in list(node.args.items()):
        if isinstance(value, exp.Expression):
            node.set(key, _sort_commutative(value))
        elif isinstance(value, list):
            node.set(key, [_sort_commutative(v)
                           if isinstance(v, exp.Expression) else v
                           for v in value])
    if isinstance(node, (exp.EQ, exp.NEQ, exp.Add, exp.Mul)) \
            and node.this is not None and node.expression is not None:
        left = node.this.sql(dialect="duckdb", normalize=True)
        right = node.expression.sql(dialect="duckdb", normalize=True)
        if right < left:
            old_left, old_right = node.this.copy(), node.expression.copy()
            node.set("this", old_right)
            node.set("expression", old_left)
    if isinstance(node, exp.In) and node.expressions:
        node.set("expressions", sorted(
            node.expressions,
            key=lambda e: e.sql(dialect="duckdb", normalize=True)))
    return node


def _normalize_aliases(tree) -> None:
    """Rename table aliases to _a1, _a2, ... in first-appearance order
    and strip output aliases. Must run BEFORE commutative sorting:
    sorting compares operand SQL text, so sorting on raw alias names
    lets a reverse-alphabetical alias rename (a/b -> z/a) flip an EQ
    operand order and produce a different hash for a pure alias clone.
    After normalization both clones compare as _a1/_a2 and sort alike."""
    alias_map: dict[str, str] = {}
    for alias in tree.find_all(exp.TableAlias):
        old = (alias.name or "").lower()
        if old and old not in alias_map:
            alias_map[old] = f"_a{len(alias_map) + 1}"
        if old:
            alias.set("this", exp.to_identifier(alias_map[old]))
    for col in tree.find_all(exp.Column):
        table = (col.table or "").lower()
        if table in alias_map:
            col.set("table", exp.to_identifier(alias_map[table]))
    for alias in tree.find_all(exp.Alias):
        if not isinstance(alias.parent, exp.Table):
            alias.set("alias", None)


def canonical_hash(sql: str) -> str:
    """Hash after alias normalization, constant folding / tautology
    elimination (AND 1=1), commutative operand sorting and trivial
    subquery/CTE unwrapping. Cosmetic and structural clones collapse;
    this is a dedup aid, not a Sybil proof on its own."""
    tree = sqlglot.parse_one(sql, read="duckdb")
    tree = _unwrap_trivial(tree)
    try:
        tree = simplify(tree)
    except Exception:
        pass
    tree = _unwrap_trivial(tree)
    _normalize_aliases(tree)
    tree = _sort_commutative(tree)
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
    pin_error = duckdb_pin_error()
    if pin_error:
        return {"error": pin_error}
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


def _cells_equal(a, b) -> bool:
    if a == b:
        return True
    # Float cells only: AVG over DECIMAL returns DOUBLE accumulated
    # in plan order, so an equivalent rewrite can differ by float
    # rounding alone. Relative tolerance 1e-9 absorbs rounding;
    # every other type (int, decimal, string, bool, null) is exact,
    # and 1 vs 1.0 still differ by type tag.
    if a[0] == "float" and b[0] == "float":
        try:
            fa, fb = float(a[1]), float(b[1])
        except (TypeError, ValueError):
            return False
        import math
        return math.isclose(fa, fb, rel_tol=1e-9, abs_tol=1e-12)
    return False


def _rows_equal(original_rows, candidate_rows, ordered: bool) -> bool:
    orig = [tuple(tuple(cell) for cell in row) for row in original_rows]
    cand = [tuple(tuple(cell) for cell in row) for row in candidate_rows]
    if len(orig) != len(cand):
        return False
    if not ordered:
        orig.sort(key=repr)
        cand.sort(key=repr)
    return all(len(o) == len(c) and all(
        _cells_equal(a, b) for a, b in zip(o, c))
        for o, c in zip(orig, cand))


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
    return EvalResult(True, "ok", logical_work=total_work, canonical_hash=digest, rows=last_rows, duckdb_version=duckdb_version())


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
        # Infrastructure failure is not evidence about the rewrite.
        if str(cand["error"]).startswith("worker_failed"):
            return False, f"candidate_worker_failed_not_a_break: {cand['error']}"
        if cand["error"] == "timeout":
            # A single wall-clock timeout may mean a loaded validator,
            # so retry once with a 4x budget. The original already
            # finished on this <=50-row counterexample database; a
            # candidate that still cannot finish is not equivalent in
            # any usable sense and must not evade the slash by timing
            # out (recursive CTEs are also rejected in validate_sql).
            cand = run_query(setup, candidate_sql, timeout_s * 4,
                             rows_by_table=rows_by_table,
                             allowed_tables=allowed_tables)
            if "error" in cand:
                if str(cand["error"]).startswith("worker_failed"):
                    return False, ("candidate_worker_failed_not_a_break: "
                                   f"{cand['error']}")
                if cand["error"] == "timeout":
                    return True, "candidate_timeout_after_retry"
                return True, f"candidate_error: {cand['error']}"
            # Retry succeeded: fall through to row comparison below.
        else:
            # Deterministic candidate errors (bad column, type error
            # on Red rows) remain breaks.
            return True, f"candidate_error: {cand['error']}"
    if orig.get("schema") != cand.get("schema"):
        return True, "schema_differ"
    if _rows_equal(orig["rows"], cand["rows"], ordered):
        return False, "rows_match_not_a_counterexample"
    return True, "rows_differ"
