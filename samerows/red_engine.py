"""Schema-agnostic Red counterexample synthesizer.

Parses validator DDL with sqlglot (types, PRIMARY KEY, NOT NULL,
UNIQUE, CHECK, REFERENCES), generates targeted micro-databases for
the classic SQL equivalence bug classes, verifies each candidate in
the real sandbox, and delta-debug shrinks the first verified break
to the smallest row set that still breaks. Nothing is returned
unverified. Rows travel structurally, never as SQL text.
"""
from __future__ import annotations

import copy

import sqlglot
from sqlglot import exp

from .sandbox import check_counterexample

MAX_CANDIDATES = 80


def parse_ddl(ddl: list[str]) -> dict[str, dict]:
    """table -> {columns: [{name,type,not_null,pk,unique}], fks, checks}"""
    schema: dict[str, dict] = {}
    for stmt in ddl or []:
        tree = sqlglot.parse_one(stmt, read="duckdb")
        if tree is None or not isinstance(tree.this, exp.Schema):
            continue
        table = tree.this.this.name.lower()
        columns, fks, checks = [], [], []
        for item in tree.this.expressions:
            if isinstance(item, exp.ColumnDef):
                col = {"name": item.name.lower(),
                       "type": (item.args.get("kind").sql(dialect="duckdb")
                                if item.args.get("kind") else "VARCHAR"),
                       "not_null": False, "pk": False, "unique": False}
                for constraint in item.args.get("constraints") or []:
                    kind = constraint.args.get("kind")
                    if isinstance(kind, exp.NotNullColumnConstraint):
                        col["not_null"] = True
                    elif isinstance(kind, exp.PrimaryKeyColumnConstraint):
                        col["pk"] = col["not_null"] = True
                    elif isinstance(kind, exp.UniqueColumnConstraint):
                        col["unique"] = True
                    elif isinstance(kind, exp.CheckColumnConstraint):
                        checks.append(kind.sql(dialect="duckdb"))
                    elif isinstance(kind, exp.Reference):
                        ref_schema = kind.this
                        ref_table = ref_schema.this.name.lower() \
                            if isinstance(ref_schema.this, exp.Table) else ""
                        ref_cols = [e.name.lower()
                                    for e in ref_schema.expressions]
                        fks.append({"column": col["name"],
                                    "ref_table": ref_table,
                                    "ref_column": ref_cols[0] if ref_cols else ""})
                columns.append(col)
            elif isinstance(item, exp.ForeignKey):
                cols = [e.name.lower() for e in item.expressions]
                ref = item.args.get("reference")
                if ref is not None and cols:
                    fks.append({"column": cols[0],
                                "ref_table": ref.this.this.name.lower()
                                if isinstance(ref.this.this, exp.Table) else "",
                                "ref_column": ""})
            elif isinstance(item, exp.CheckColumnConstraint):
                checks.append(item.sql(dialect="duckdb"))
        schema[table] = {"columns": columns, "fks": fks, "checks": checks}
    return schema


def _default(col: dict, n: int):
    """Deterministic base value; n varies PK/UNIQUE columns."""
    type_name = col["type"].upper()
    if any(t in type_name for t in ("INT", "BIGINT", "SMALLINT")):
        return n
    if any(t in type_name for t in ("DOUBLE", "FLOAT", "DECIMAL",
                                    "NUMERIC", "REAL")):
        return float(n) + 0.5
    if "BOOL" in type_name:
        return True
    if "DATE" in type_name:
        return f"2026-01-{min(n, 28):02d}"
    return f"{col['name']}_{n}"


def _base_row(schema, table, n, parent_rows):
    row = []
    fk_by_col = {fk["column"]: fk for fk in schema[table]["fks"]}
    for col in schema[table]["columns"]:
        fk = fk_by_col.get(col["name"])
        if fk and fk["ref_table"] in parent_rows \
                and parent_rows[fk["ref_table"]]:
            ref_cols = [c["name"] for c in schema[fk["ref_table"]]["columns"]]
            idx = ref_cols.index(fk["ref_column"]) \
                if fk["ref_column"] in ref_cols else 0
            row.append(parent_rows[fk["ref_table"]][0][idx])
        elif col["pk"] or col["unique"]:
            row.append(_default(col, n))
        else:
            row.append(_default(col, 1))
    return row


def _rows(schema, spec: dict[str, int]) -> dict[str, list[list]]:
    """spec table->row count, parents built first in DDL order."""
    out: dict[str, list[list]] = {}
    for table in schema:
        out[table] = [_base_row(schema, table, i + 1, out)
                      for i in range(spec.get(table, 0))]
    return out


def candidate_databases(schema) -> list[tuple[str, dict]]:
    """Targeted micro-databases, highest-value bug classes first."""
    tables = list(schema)
    candidates: list[tuple[str, dict]] = []

    def add(pattern, rows):
        candidates.append((pattern, rows))

    # Orphan parent / empty child: each table populated alone, and
    # every table populated except one child left empty.
    for table in tables:
        add("orphan_parent_empty_child",
            _rows(schema, {table: 1}))
    for table in tables:
        add("empty_child_table",
            _rows(schema, {t: (0 if t == table else 1) for t in tables}))
    # Two parents, children only attach to the first (FK default):
    # the second parent is the empty side an inner join drops.
    add("two_parents_one_empty_side",
        _rows(schema, {t: 2 for t in tables}))
    add("base_one_row_each", _rows(schema, {t: 1 for t in tables}))
    # Fan-out: one parent, many near-duplicate children.
    add("fanout_duplicates",
        _rows(schema, {t: (3 if i == len(tables) - 1 else 1)
                       for i, t in enumerate(tables)}))
    # NULL injection on every nullable column.
    for table in tables:
        for idx, col in enumerate(schema[table]["columns"]):
            if col["not_null"]:
                continue
            rows = _rows(schema, {t: 2 for t in tables})
            if rows[table]:
                rows[table][0][idx] = None
            add(f"null_injection:{table}.{col['name']}", rows)
    # Unseen domain / boundary values per column.
    for table in tables:
        for idx, col in enumerate(schema[table]["columns"]):
            type_name = col["type"].upper()
            if any(t in type_name for t in ("CHAR", "TEXT", "VARCHAR")):
                values = ["void", "__unseen__", "", " "]
            elif any(t in type_name for t in ("INT", "DOUBLE", "FLOAT",
                                              "DECIMAL", "NUMERIC")):
                values = [0, -1, 999999.99]
            else:
                continue
            for value in values:
                if col["pk"] or col["unique"]:
                    continue
                rows = _rows(schema, {t: 2 for t in tables})
                if rows[table]:
                    rows[table][0][idx] = value
                add(f"boundary:{table}.{col['name']}={value!r}", rows)
    # Duplicate non-PK values across parents (region-style columns).
    add("duplicate_non_pk", _rows(schema, {t: 3 for t in tables}))
    add("empty_all_tables", _rows(schema, {t: 0 for t in tables}))
    return candidates[:MAX_CANDIDATES]


def _total(rows) -> int:
    return sum(len(v) for v in rows.values())


def shrink(original_sql, target_sql, ddl, allowed, rows):
    """Greedy delta debugging: drop rows, then simplify values, while
    the counterexample still verifies in the sandbox."""
    def breaks(candidate) -> bool:
        if _total(candidate) == 0:
            return False
        ok, _ = check_counterexample(
            original_sql, target_sql, list(ddl), allowed,
            rows_by_table=candidate)
        return ok

    rows = copy.deepcopy(rows)
    improved = True
    while improved:
        improved = False
        for table in list(rows):
            for i in range(len(rows[table])):
                trial = copy.deepcopy(rows)
                del trial[table][i]
                if breaks(trial):
                    rows, improved = trial, True
                    break
            if improved:
                break
    for table in list(rows):
        for i, row in enumerate(rows[table]):
            for j, value in enumerate(row):
                if isinstance(value, str):
                    simples = ("x", "")
                elif isinstance(value, bool):
                    simples = (False,)
                elif isinstance(value, (int, float)):
                    simples = (0, 1)
                else:
                    simples = (None,)
                for simple in (None,) + simples:
                    if value == simple:
                        continue
                    trial = copy.deepcopy(rows)
                    trial[table][i][j] = simple
                    if breaks(trial):
                        rows = trial
                        break
    return rows


def find_counterexample(original_sql, target_sql, ddl, allowed_tables):
    """First verified break, shrunk. Returns dict or None."""
    allowed = {t.lower() for t in allowed_tables}
    schema = parse_ddl(ddl)
    if not schema:
        return None
    for pattern, rows in candidate_databases(schema):
        if _total(rows) == 0:
            continue
        is_break, _reason = check_counterexample(
            original_sql, target_sql, list(ddl), allowed,
            rows_by_table=rows)
        if is_break:
            shrunk = shrink(original_sql, target_sql, ddl, allowed, rows)
            verified, _ = check_counterexample(
                original_sql, target_sql, list(ddl), allowed,
                rows_by_table=shrunk)
            if verified:
                return {"rows_by_table": shrunk, "pattern": pattern,
                        "verified": True}
    return None
