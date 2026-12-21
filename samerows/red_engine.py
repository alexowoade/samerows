"""Schema-agnostic Red counterexample synthesizer.

Parses validator DDL with sqlglot (types, PRIMARY KEY, NOT NULL,
UNIQUE, CHECK, REFERENCES), generates targeted micro-databases for
the classic SQL equivalence bug classes, verifies each candidate in
the real sandbox, and delta-debug shrinks the first verified break
to the smallest row set that still breaks. Nothing is returned
unverified. Rows travel structurally, never as SQL text.

AST-guided candidates (when original/target SQL are supplied):
literal/boundary mining from comparisons, IN lists and CASE
branches in both queries; HAVING aggregate thresholds turned into
group sizes k-1/k/k+1; and AST-diff targeting for LEFT->INNER join,
dropped DISTINCT, missing WHERE predicates and NOT IN over a
nullable column. Diff-targeted classes are tried first, then
HAVING, then literal boundaries, then the generic bug classes.
Without SQL, candidate_databases(schema) returns exactly the
generic classes (the Blue miner's self-verification databases).
"""
from __future__ import annotations

import copy
import datetime
import math

import sqlglot
from sqlglot import exp

from .sandbox import check_counterexample

MAX_CANDIDATES = 80
_MISSING = object()


# --- DDL parsing ------------------------------------------------------

def parse_ddl(ddl: list[str]) -> dict[str, dict]:
    """table -> {columns: [{name,type,not_null,pk,unique}], fks, checks}

    Column- and table-level PRIMARY KEY / UNIQUE / FOREIGN KEY /
    CHECK are all honoured; a composite FK emits one entry per
    column pair so generators can keep the pair consistent.
    """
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
                    ref_table = ref.this.this.name.lower() \
                        if isinstance(ref.this.this, exp.Table) else ""
                    ref_cols = [e.name.lower()
                                for e in ref.this.expressions]
                    for i, col_name in enumerate(cols):
                        fks.append({
                            "column": col_name,
                            "ref_table": ref_table,
                            "ref_column": ref_cols[i]
                            if i < len(ref_cols) else ""})
            elif isinstance(item, exp.PrimaryKey):
                names = {e.name.lower() for e in item.expressions}
                for col in columns:
                    if col["name"] in names:
                        col["pk"] = col["not_null"] = True
            elif isinstance(item, exp.UniqueColumnConstraint):
                inner = item.this
                names = {e.name.lower()
                         for e in getattr(inner, "expressions", []) or []}
                for col in columns:
                    if col["name"] in names:
                        col["unique"] = True
            elif isinstance(item, exp.CheckColumnConstraint):
                checks.append(item.sql(dialect="duckdb"))
        schema[table] = {"columns": columns, "fks": fks, "checks": checks}
    return schema


# --- types and CHECK rules (shared with the generator) ----------------

def is_int_type(type_name: str) -> bool:
    return any(t in type_name.upper()
               for t in ("INT", "BIGINT", "SMALLINT", "TINYINT", "HUGEINT"))


def is_float_type(type_name: str) -> bool:
    return any(t in type_name.upper() for t in
               ("DOUBLE", "FLOAT", "DECIMAL", "NUMERIC", "REAL"))


def is_string_type(type_name: str) -> bool:
    return any(t in type_name.upper()
               for t in ("CHAR", "TEXT", "VARCHAR", "STRING", "UUID"))


def is_bool_type(type_name: str) -> bool:
    return "BOOL" in type_name.upper()


def is_date_type(type_name: str) -> bool:
    return "DATE" in type_name.upper() and "TIME" not in type_name.upper()


def is_timestamp_type(type_name: str) -> bool:
    return "TIMESTAMP" in type_name.upper() or "DATETIME" in type_name.upper()


def literal_value(node):
    """Python value of a literal AST node, or _MISSING."""
    if isinstance(node, exp.Literal):
        if node.is_string:
            return node.name
        try:
            return int(node.name)
        except ValueError:
            try:
                return float(node.name)
            except ValueError:
                return _MISSING
    if isinstance(node, exp.Boolean):
        return bool(node.this)
    if isinstance(node, exp.Null):
        return None
    if isinstance(node, exp.Neg):
        inner = literal_value(node.this)
        if isinstance(inner, (int, float)) and not isinstance(inner, bool):
            return -inner
    return _MISSING


_COMPARISONS = (exp.EQ, exp.NEQ, exp.GT, exp.LT, exp.GTE, exp.LTE)
_FLIP = {exp.GT: exp.LT, exp.LT: exp.GT, exp.GTE: exp.LTE,
         exp.LTE: exp.GTE, exp.EQ: exp.EQ, exp.NEQ: exp.NEQ}


def _conjuncts(node):
    if isinstance(node, exp.And):
        return _conjuncts(node.this) + _conjuncts(node.expression)
    return [node] if node is not None else []


def check_rules(schema) -> dict[str, dict[str, dict]]:
    """Parse simple CHECKs into per-column rules, best effort.

    Handles `col op literal`, `literal op col`, `col IN (...)`,
    `col BETWEEN a AND b`, AND-combinations of those. Anything else
    (cross-column, function calls, OR) is ignored: generated data is
    then best-effort against that CHECK, never claimed proven.
    Rule: {in, eq, neq, lo: (value, inclusive), hi: (value, inclusive)}
    """
    rules: dict[str, dict[str, dict]] = {}
    for table, info in (schema or {}).items():
        col_names = {c["name"] for c in info["columns"]}
        table_rules: dict[str, dict] = {}
        for check in info.get("checks") or []:
            text = check.strip()
            if text.upper().startswith("CHECK"):
                text = text[5:].strip()
            if text.startswith("(") and text.endswith(")"):
                text = text[1:-1]
            try:
                tree = sqlglot.parse_one(
                    f"SELECT * FROM t WHERE {text}", read="duckdb")
                expr = tree.args["where"].this
            except Exception:
                continue
            for node in _conjuncts(expr):
                col_name, op, value = None, None, _MISSING
                if isinstance(node, _COMPARISONS):
                    for side, other, flip in (
                            (node.this, node.expression, False),
                            (node.expression, node.this, True)):
                        if isinstance(side, exp.Column) \
                                and side.name.lower() in col_names:
                            value = literal_value(other)
                            if value is not _MISSING:
                                col_name = side.name.lower()
                                op = _FLIP[type(node)] if flip else type(node)
                            break
                    if col_name is None:
                        continue
                    rule = table_rules.setdefault(col_name, {})
                    if op is exp.EQ:
                        rule["eq"] = value
                    elif op is exp.NEQ:
                        rule.setdefault("neq", []).append(value)
                    elif op in (exp.GT, exp.GTE):
                        bound = (value, op is exp.GTE)
                        if "lo" not in rule or value > rule["lo"][0]:
                            rule["lo"] = bound
                    elif op in (exp.LT, exp.LTE):
                        bound = (value, op is exp.LTE)
                        if "hi" not in rule or value < rule["hi"][0]:
                            rule["hi"] = bound
                elif isinstance(node, exp.In) \
                        and isinstance(node.this, exp.Column) \
                        and node.this.name.lower() in col_names:
                    values = [literal_value(e) for e in node.expressions]
                    values = [v for v in values if v is not _MISSING]
                    if values:
                        table_rules.setdefault(
                            node.this.name.lower(), {})["in"] = values
                elif isinstance(node, exp.Between) \
                        and isinstance(node.this, exp.Column) \
                        and node.this.name.lower() in col_names:
                    lo = literal_value(node.args.get("low"))
                    hi = literal_value(node.args.get("high"))
                    rule = table_rules.setdefault(node.this.name.lower(), {})
                    if lo is not _MISSING:
                        rule["lo"] = (lo, True)
                    if hi is not _MISSING:
                        rule["hi"] = (hi, True)
        if table_rules:
            rules[table] = table_rules
    return rules


def _rule_for(schema, table, col_name, rules=None):
    rules = check_rules(schema) if rules is None else rules
    return rules.get(table, {}).get(col_name, {})


def value_satisfies_checks(schema, table, col_name, value, rules=None) -> bool:
    """True if value passes the parsed simple CHECKs (NULL passes a
    SQL CHECK, so None always satisfies here; NOT NULL is separate)."""
    if value is None:
        return True
    rule = _rule_for(schema, table, col_name, rules)
    if "eq" in rule and value != rule["eq"]:
        return False
    if "in" in rule and value not in rule["in"]:
        return False
    if value in rule.get("neq", []):
        return False
    try:
        if "lo" in rule:
            bound, inclusive = rule["lo"]
            if value < bound or (value == bound and not inclusive):
                return False
        if "hi" in rule:
            bound, inclusive = rule["hi"]
            if value > bound or (value == bound and not inclusive):
                return False
    except TypeError:
        return True  # incomparable types: best effort
    return True


def clamp_value(schema, table, col, value, rules=None, variant=0):
    """Clamp value into the parsed CHECK domain for its column.

    variant rotates IN-list / EQ choices so PK/UNIQUE columns under
    an IN CHECK still vary row to row (cycling if the list is
    shorter than the row count: best effort, documented)."""
    if value is None:
        return None
    rule = _rule_for(schema, table, col["name"], rules)
    if "eq" in rule:
        return rule["eq"]
    if "in" in rule and rule["in"]:
        if value in rule["in"]:
            return value
        return rule["in"][variant % len(rule["in"])]
    int_col = is_int_type(col["type"])
    for key, is_lo in (("lo", True), ("hi", False)):
        if key not in rule:
            continue
        bound, inclusive = rule[key]
        try:
            violates = (value < bound or (value == bound and not inclusive)) \
                if is_lo else \
                (value > bound or (value == bound and not inclusive))
        except TypeError:
            continue
        if not violates:
            continue
        if isinstance(bound, bool) or not isinstance(bound, (int, float)):
            value = bound
        elif inclusive:
            value = bound
        elif int_col:
            value = int(bound) + (1 if is_lo else -1)
        else:
            # Strict float bound: step inside, but if the other bound
            # is close, land on the midpoint instead of overshooting.
            other = rule.get("hi" if is_lo else "lo")
            if other and isinstance(other[0], (int, float)) \
                    and abs(other[0] - bound) < 0.02:
                value = (bound + other[0]) / 2.0
            else:
                value = bound + (0.01 if is_lo else -0.01)
    if value in rule.get("neq", []):
        if isinstance(value, bool):
            value = not value
        elif isinstance(value, (int, float)):
            value = value + (1 if int_col else 0.01)
            if not value_satisfies_checks(schema, table, col["name"],
                                          value, rules):
                value = value - (2 if int_col else 0.02)
        elif isinstance(value, str):
            value = value + "_x"
    if int_col and isinstance(value, float):
        value = int(round(value))
    return value


# --- base rows --------------------------------------------------------

def _default(col: dict, n: int):
    """Deterministic base value; n varies PK/UNIQUE columns."""
    type_name = col["type"].upper()
    if is_bool_type(type_name):
        return True
    if is_int_type(type_name):
        return n
    if is_float_type(type_name):
        return float(n) + 0.5
    if is_timestamp_type(type_name):
        return f"2026-01-{min(n, 28):02d} 00:00:00"
    if is_date_type(type_name):
        return f"2026-01-{min(n, 28):02d}"
    if "UUID" in type_name:
        return f"00000000-0000-0000-0000-{n:012d}"
    return f"{col['name']}_{n}"


def _topo_tables(schema) -> list[str]:
    """Parents before children (stable in DDL order); cycles and
    self-references fall back to DDL order, best effort."""
    order, done, remaining = [], set(), list(schema)
    while remaining:
        progressed = False
        for table in list(remaining):
            deps = {fk["ref_table"] for fk in schema[table]["fks"]
                    if fk["ref_table"] in schema
                    and fk["ref_table"] != table}
            if deps <= done:
                order.append(table)
                done.add(table)
                remaining.remove(table)
                progressed = True
        if not progressed:
            order.extend(remaining)
            break
    return order


def _col_index(schema, table, col_name) -> int:
    names = [c["name"] for c in schema[table]["columns"]]
    return names.index(col_name) if col_name in names else 0


def _base_row(schema, table, n, parent_rows, rules=None):
    row = []
    fk_by_col = {fk["column"]: fk for fk in schema[table]["fks"]}
    for col in schema[table]["columns"]:
        fk = fk_by_col.get(col["name"])
        parents = parent_rows.get(fk["ref_table"]) if fk else None
        if fk and parents:
            # All children attach to the first parent: later parents
            # are the empty side an inner join drops.
            row.append(parents[0][_col_index(schema, fk["ref_table"],
                                             fk["ref_column"])])
        elif fk and not col["not_null"] and not col["pk"]:
            row.append(None)  # parent empty: NULL keeps the FK valid
        elif col["pk"] or col["unique"]:
            row.append(clamp_value(schema, table, col,
                                   _default(col, n), rules, variant=n - 1))
        else:
            row.append(clamp_value(schema, table, col,
                                   _default(col, 1), rules))
    return row


def _rows(schema, spec: dict[str, int], rules=None) -> dict[str, list[list]]:
    """spec table->row count, parents built first (topological)."""
    rules = check_rules(schema) if rules is None else rules
    out: dict[str, list[list]] = {}
    for table in _topo_tables(schema):
        out[table] = [_base_row(schema, table, i + 1, out, rules)
                      for i in range(spec.get(table, 0))]
    return {table: out.get(table, []) for table in schema}


def _ensure_fk_parents(schema, rows, table, col_name, values):
    """Add parent rows so FK values in `values` actually reference
    something (literal-mined FK values otherwise fail insertion)."""
    fk = next((f for f in schema[table]["fks"]
               if f["column"] == col_name), None)
    if fk is None or fk["ref_table"] not in schema:
        return rows
    ref_table, ref_col = fk["ref_table"], fk["ref_column"]
    ref_idx = _col_index(schema, ref_table, ref_col)
    existing = {r[ref_idx] for r in rows.get(ref_table, [])}
    rules = check_rules(schema)
    for value in values:
        if value is None or value in existing:
            continue
        n = len(rows[ref_table]) + 1
        parent = _base_row(schema, ref_table, n, rows, rules)
        parent[ref_idx] = value
        rows[ref_table].append(parent)
        existing.add(value)
    return rows


# --- generic bug classes (unchanged order without SQL) ----------------

def _generic_candidates(schema) -> list[tuple[str, dict]]:
    tables = list(schema)
    rules = check_rules(schema)
    candidates: list[tuple[str, dict]] = []

    def add(pattern, rows):
        candidates.append((pattern, rows))

    # Orphan parent / empty child: each table populated alone, and
    # every table populated except one child left empty.
    for table in tables:
        add("orphan_parent_empty_child",
            _rows(schema, {table: 1}, rules))
    for table in tables:
        add("empty_child_table",
            _rows(schema, {t: (0 if t == table else 1) for t in tables},
                 rules))
    # Two parents, children only attach to the first (FK default):
    # the second parent is the empty side an inner join drops.
    add("two_parents_one_empty_side",
        _rows(schema, {t: 2 for t in tables}, rules))
    add("base_one_row_each", _rows(schema, {t: 1 for t in tables}, rules))
    # Fan-out: one parent, many near-duplicate children.
    add("fanout_duplicates",
        _rows(schema, {t: (3 if i == len(tables) - 1 else 1)
                       for i, t in enumerate(tables)}, rules))
    # NULL injection on every nullable column.
    for table in tables:
        for idx, col in enumerate(schema[table]["columns"]):
            if col["not_null"]:
                continue
            rows = _rows(schema, {t: 2 for t in tables}, rules)
            if rows[table]:
                rows[table][0][idx] = None
            add(f"null_injection:{table}.{col['name']}", rows)
    # Unseen domain / boundary values per column. FK columns are
    # skipped here (a boundary value with no parent row cannot be
    # inserted); literal mining ensures parents for those instead.
    fk_cols = {(t, fk["column"]) for t in tables
               for fk in schema[t]["fks"]}
    for table in tables:
        for idx, col in enumerate(schema[table]["columns"]):
            if col["pk"] or col["unique"] \
                    or (table, col["name"]) in fk_cols:
                continue
            type_name = col["type"].upper()
            if is_string_type(type_name):
                values = ["void", "__unseen__", "", " "]
            elif is_int_type(type_name):
                values = [0, -1, 999999]
            elif is_float_type(type_name):
                values = [0.0, -1.0, 999999.99]
            else:
                continue
            for value in values:
                if not value_satisfies_checks(schema, table,
                                              col["name"], value, rules):
                    continue
                rows = _rows(schema, {t: 2 for t in tables}, rules)
                if rows[table]:
                    rows[table][0][idx] = value
                add(f"boundary:{table}.{col['name']}={value!r}", rows)
    # Duplicate non-PK values across parents (region-style columns).
    add("duplicate_non_pk", _rows(schema, {t: 3 for t in tables}, rules))
    add("empty_all_tables", _rows(schema, {t: 0 for t in tables}, rules))
    return candidates


# --- AST mining ---------------------------------------------------------

def _parse(sql):
    if not sql:
        return None
    try:
        return sqlglot.parse_one(sql, read="duckdb")
    except Exception:
        return None


def _alias_map(tree, schema) -> dict[str, str]:
    mapping = {t: t for t in schema}
    if tree is None:
        return mapping
    for table_node in tree.find_all(exp.Table):
        name = table_node.name.lower()
        if name in schema:
            alias = table_node.args.get("alias")
            if alias is not None and alias.name:
                mapping[alias.name.lower()] = name
    return mapping


def _resolve_column(col_node, alias_map, schema):
    """[(table, column_dict)] a Column node could refer to."""
    name = col_node.name.lower()
    qualifier = (col_node.table or "").lower()
    if qualifier:
        table = alias_map.get(qualifier)
        if table and any(c["name"] == name
                         for c in schema[table]["columns"]):
            col = next(c for c in schema[table]["columns"]
                       if c["name"] == name)
            return [(table, col)]
        return []
    out = []
    for table, info in schema.items():
        for col in info["columns"]:
            if col["name"] == name:
                out.append((table, col))
    return out


def _mine_literals(schema, trees, alias_maps=None):
    """Comparison / IN / BETWEEN / CASE literals tied to a column.

    Returns list of {table, col, op, value} with op in
    eq/neq/gt/lt/gte/lte/in/between_lo/between_hi/case/like/is_null.
    """
    mined, seen = [], set()

    def record(col_node, op, value, alias_map):
        if value is _MISSING:
            return
        for table, col in _resolve_column(col_node, alias_map, schema):
            key = (table, col["name"], op, repr(value))
            if key not in seen:
                seen.add(key)
                mined.append({"table": table, "col": col,
                              "op": op, "value": value})

    op_names = {exp.EQ: "eq", exp.NEQ: "neq", exp.GT: "gt",
                exp.LT: "lt", exp.GTE: "gte", exp.LTE: "lte"}
    for i, tree in enumerate(trees):
        if tree is None:
            continue
        alias_map = (alias_maps[i] if alias_maps and i < len(alias_maps)
                     else _alias_map(tree, schema))
        for node in tree.walk():
            if isinstance(node, _COMPARISONS):
                for side, other, flip in (
                        (node.this, node.expression, False),
                        (node.expression, node.this, True)):
                    if isinstance(side, exp.Column):
                        op = _FLIP[type(node)] if flip else type(node)
                        record(side, op_names[op],
                               literal_value(other), alias_map)
            elif isinstance(node, exp.In) \
                    and isinstance(node.this, exp.Column):
                for element in node.expressions or []:
                    record(node.this, "in", literal_value(element),
                           alias_map)
            elif isinstance(node, exp.Between) \
                    and isinstance(node.this, exp.Column):
                record(node.this, "between_lo",
                       literal_value(node.args.get("low")), alias_map)
                record(node.this, "between_hi",
                       literal_value(node.args.get("high")), alias_map)
            elif isinstance(node, exp.Case) \
                    and isinstance(node.this, exp.Column):
                # Simple CASE: CASE status WHEN 'paid' THEN ...
                for branch in node.args.get("ifs") or []:
                    record(node.this, "case",
                           literal_value(branch.this), alias_map)
            elif isinstance(node, (exp.Like, exp.ILike)) \
                    and isinstance(node.this, exp.Column):
                pattern = literal_value(node.expression)
                if isinstance(pattern, str):
                    record(node.this, "like",
                           pattern.replace("%", "").replace("_", ""),
                           alias_map)
            elif isinstance(node, exp.Is) \
                    and isinstance(node.this, exp.Column) \
                    and isinstance(node.expression, exp.Null):
                record(node.this, "is_null", None, alias_map)
    return mined


def _boundary_values(col, value, rules, schema, table):
    """Values around a mined literal, int-aware, CHECK-filtered.

    Numeric: v, v-1, v+1 and (non-int columns) v-0.01, v+0.01.
    String: s, case flips, unseen sibling. Date strings on a date
    column: s and +/- 1 day. Bool: both. None: NULL if nullable.
    """
    if value is None:
        values = [None] if not col["not_null"] else []
    elif isinstance(value, bool):
        values = [value, not value]
    elif isinstance(value, (int, float)):
        if is_int_type(col["type"]):
            base = math.floor(value)
            values = [base, base - 1, base + 1,
                      math.ceil(value), math.ceil(value) + 1]
        else:
            v = float(value)
            values = [v, v - 1, v + 1, v - 0.01, v + 0.01]
    elif isinstance(value, str):
        values = [value]
        if is_date_type(col["type"]) or is_timestamp_type(col["type"]):
            try:
                day = datetime.date.fromisoformat(value[:10])
                values += [(day - datetime.timedelta(days=1)).isoformat(),
                           (day + datetime.timedelta(days=1)).isoformat()]
            except ValueError:
                pass
        for variant in (value.swapcase(), value.lower(), value.upper(),
                        f"{value}__unseen", "__unseen__"):
            if variant not in values:
                values.append(variant)
    else:
        values = []
    out = []
    for v in values:
        if v is None and col["not_null"]:
            continue
        if not value_satisfies_checks(schema, table, col["name"], v, rules):
            continue
        if v not in out:
            out.append(v)
    return out


def _rows_with_values(schema, table, col_name, values, rules):
    """One row per value in `table` (other tables one base row),
    FK parents ensured for mined FK values."""
    spec = {t: 1 for t in schema}
    spec[table] = max(len(values), 1)
    rows = _rows(schema, spec, rules)
    idx = _col_index(schema, table, col_name)
    for row, value in zip(rows[table], values):
        row[idx] = value
    _ensure_fk_parents(schema, rows, table, col_name, values)
    return rows


def _where_conjuncts(tree):
    out = {}
    if tree is None:
        return out
    for where in tree.find_all(exp.Where):
        for node in _conjuncts(where.this):
            out[node.sql(dialect="duckdb", normalize=True)] = node
    return out


def _satisfying_violating(col, op, value):
    """(inside, outside) pair for a predicate, or None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        step = 1 if is_int_type(col["type"]) else 0.01
        pairs = {"eq": (value, value + 1), "neq": (value + 1, value),
                 "gt": (value + step, value),
                 "gte": (value, value - step),
                 "lt": (value - step, value),
                 "lte": (value, value + step),
                 "in": (value, value + 1), "case": (value, value + 1),
                 "between_lo": (value, value - step),
                 "between_hi": (value, value + step)}
        return pairs.get(op)
    if isinstance(value, str):
        unseen = f"{value}__unseen"
        if op in ("eq", "in", "case", "like"):
            return (value, unseen)
        if op == "neq":
            return (unseen, value)
    return None


def _diff_candidates(schema, original, target, rules):
    """AST-diff targeted classes, highest signal first."""
    out = []
    tables = list(schema)
    if original is None or target is None:
        return out

    def join_sides(tree):
        sides = []
        for join in tree.find_all(exp.Join):
            side = (join.args.get("side") or "").upper()
            sides.append(side if side in ("LEFT", "RIGHT", "FULL")
                         else "INNER")
        return sides

    orig_outer = sum(1 for s in join_sides(original) if s != "INNER")
    target_outer = sum(1 for s in join_sides(target) if s != "INNER")
    if orig_outer != target_outer:
        # LEFT->INNER (or the reverse): the empty side is the break.
        label = "left_join_to_inner" if orig_outer > target_outer \
            else "inner_join_to_outer"
        out.append((f"ast_diff:{label}:two_parents_one_empty_side",
                    _rows(schema, {t: 2 for t in tables}, rules)))
        for table in tables:
            out.append((f"ast_diff:{label}:orphan_parent",
                        _rows(schema, {table: 1}, rules)))

    def distinct_count(tree):
        return sum(1 for _ in tree.find_all(exp.Distinct))

    if distinct_count(original) != distinct_count(target):
        label = "dropped_distinct" \
            if distinct_count(original) > distinct_count(target) \
            else "added_distinct"
        # Base rows duplicate every non-PK value: DISTINCT collapses
        # them, its absence does not.
        out.append((f"ast_diff:{label}:duplicate_rows",
                    _rows(schema, {t: 2 for t in tables}, rules)))
        out.append((f"ast_diff:{label}:fanout_duplicates",
                    _rows(schema, {t: (3 if i == len(tables) - 1 else 1)
                                   for i, t in enumerate(tables)}, rules)))

    orig_where = _where_conjuncts(original)
    target_where = _where_conjuncts(target)
    for label, conjuncts in (("missing_where_predicate",
                              {k: v for k, v in orig_where.items()
                               if k not in target_where}),
                             ("extra_where_predicate",
                              {k: v for k, v in target_where.items()
                               if k not in orig_where})):
        # Mine each diff conjunct with the real queries' alias maps
        # so qualified columns (o.status) still resolve.
        merged_alias = {**_alias_map(original, schema),
                        **_alias_map(target, schema)}
        mined = []
        for node in conjuncts.values():
            wrapper = exp.Select()
            wrapper.set("where", exp.Where(this=node.copy()))
            mined.extend(_mine_literals(schema, [wrapper],
                                        alias_maps=[merged_alias]))
        seen_cols = set()
        for item in mined:
            key = (item["table"], item["col"]["name"])
            if key in seen_cols:
                continue
            pair = _satisfying_violating(item["col"], item["op"],
                                         item["value"])
            if pair is None:
                continue
            values = [v for v in pair
                      if value_satisfies_checks(
                          schema, item["table"], item["col"]["name"],
                          v, rules)]
            if len(values) < 2:
                continue
            seen_cols.add(key)
            out.append((
                f"ast_diff:{label}:{item['table']}.{item['col']['name']}",
                _rows_with_values(schema, item["table"],
                                  item["col"]["name"], values, rules)))

    # NOT IN over a nullable subquery column: one NULL makes every
    # NOT IN comparison UNKNOWN, so the original returns nothing
    # where a NULL-filtered / NOT EXISTS rewrite returns rows.
    for tree in (original, target):
        for node in tree.find_all(exp.Not):
            inner = node.this
            if not isinstance(inner, exp.In):
                continue
            query = inner.args.get("query")
            if query is None:
                continue
            select = query.this if isinstance(query, exp.Subquery) else query
            if not isinstance(select, exp.Select) \
                    or not select.expressions:
                continue
            sub_col = select.expressions[0]
            if not isinstance(sub_col, exp.Column):
                continue
            sub_alias = _alias_map(select, schema)
            for table, col in _resolve_column(sub_col, sub_alias, schema):
                if col["not_null"] or col["pk"]:
                    continue
                rows = _rows(schema, {t: 2 for t in tables}, rules)
                idx = _col_index(schema, table, col["name"])
                if rows[table]:
                    rows[table][0][idx] = None
                out.append((
                    f"ast_diff:not_in_nullable:{table}.{col['name']}",
                    rows))
    return out


def _having_candidates(schema, trees, rules):
    """HAVING aggregate threshold k -> groups of size k-1, k, k+1."""
    out, seen = [], set()
    for tree in trees:
        if tree is None:
            continue
        alias_map = _alias_map(tree, schema)
        for select in tree.find_all(exp.Select):
            having = select.args.get("having")
            if having is None:
                continue
            group_cols = []
            group = select.args.get("group")
            if group is not None:
                for expr_node in group.expressions or []:
                    if isinstance(expr_node, exp.Column):
                        group_cols.extend(_resolve_column(
                            expr_node, alias_map, schema))
            for node in _conjuncts(having.this):
                if not isinstance(node, _COMPARISONS):
                    continue
                agg, literal = None, _MISSING
                for side, other in ((node.this, node.expression),
                                    (node.expression, node.this)):
                    if isinstance(side, (exp.Count, exp.Sum, exp.Avg,
                                         exp.Min, exp.Max)):
                        agg, literal = side, literal_value(other)
                if agg is None or not isinstance(literal, (int, float)) \
                        or isinstance(literal, bool):
                    continue
                k = int(literal)
                if k < 1 or k > 100:
                    continue  # group sizes stay micro-database sized
                # Main table: group column's table, else aggregate
                # argument's, else first FROM table in the schema.
                main = group_cols[0][0] if group_cols else None
                if main is None and isinstance(agg.this, exp.Column):
                    resolved = _resolve_column(agg.this, alias_map, schema)
                    main = resolved[0][0] if resolved else None
                if main is None:
                    for table_node in select.find_all(exp.Table):
                        if table_node.name.lower() in schema:
                            main = table_node.name.lower()
                            break
                if main is None:
                    continue
                key = (main, k, tuple(c["name"] for _, c in group_cols))
                if key in seen:
                    continue
                seen.add(key)
                sizes = [s for s in (k - 1, k, k + 1) if s >= 1]
                agg_name = type(agg).__name__.lower()
                if group_cols:
                    # One database, one group per size: any threshold
                    # discrepancy (=k vs >=k vs >k) shows at once.
                    total = sum(sizes)
                    spec = {t: 1 for t in schema}
                    spec[main] = total
                    rows = _rows(schema, spec, rules)
                    pos = 0
                    for group_idx, size in enumerate(sizes):
                        for table, col in group_cols:
                            if table != main:
                                continue
                            idx = _col_index(schema, main, col["name"])
                            rule = _rule_for(schema, main, col["name"],
                                             rules)
                            if "in" in rule and rule["in"]:
                                value = rule["in"][group_idx
                                                   % len(rule["in"])]
                            elif is_string_type(col["type"]):
                                value = f"{col['name']}_g{size}"
                            elif is_bool_type(col["type"]):
                                value = group_idx % 2 == 0
                            elif is_date_type(col["type"]):
                                value = f"2026-02-{group_idx + 1:02d}"
                            else:
                                value = clamp_value(
                                    schema, main, col,
                                    _default(col, group_idx + 1), rules)
                            for row in rows[main][pos:pos + size]:
                                row[idx] = value
                            _ensure_fk_parents(schema, rows, main,
                                               col["name"], [value])
                        pos += size
                    out.append((
                        f"having_threshold:{agg_name}={k}:"
                        f"group_sizes_{'_'.join(map(str, sizes))}", rows))
                for size in sizes:
                    spec = {t: 1 for t in schema}
                    spec[main] = size
                    out.append((
                        f"having_threshold:{agg_name}={k}:group_size_{size}",
                        _rows(schema, spec, rules)))
    return out


def _literal_candidates(schema, mined, rules):
    out = []
    by_column: dict[tuple, list] = {}
    for item in mined:
        values = _boundary_values(item["col"], item["value"], rules,
                                  schema, item["table"])
        bucket = by_column.setdefault(
            (item["table"], item["col"]["name"]), [])
        for value in values:
            if value not in bucket:
                bucket.append(value)
    # Combined per column first: every boundary value in one
    # database, so a range/filter discrepancy breaks immediately
    # and shrink reduces it to the offending row.
    for (table, col_name), values in by_column.items():
        if not values:
            continue
        out.append((f"literal_boundary:{table}.{col_name}",
                    _rows_with_values(schema, table, col_name,
                                      values[:20], rules)))
    for item in mined:
        values = _boundary_values(item["col"], item["value"], rules,
                                  schema, item["table"])
        if not values:
            continue
        # Exact literal plus one sibling: the minimal filter test.
        pair = values[:1] + values[-1:] if len(values) > 1 else values
        out.append((
            f"literal:{item['table']}.{item['col']['name']}="
            f"{item['value']!r}",
            _rows_with_values(schema, item["table"],
                              item["col"]["name"], pair, rules)))
    return out


def candidate_databases(schema, original_sql=None, target_sql=None) \
        -> list[tuple[str, dict]]:
    """Targeted micro-databases, highest-value bug classes first.

    With original/target SQL: AST-diff classes, HAVING group sizes
    and literal boundaries precede the generic classes. Without
    SQL the generic list is returned unchanged (miner signature).
    """
    if not schema:
        return []
    rules = check_rules(schema)
    candidates: list[tuple[str, dict]] = []
    if original_sql or target_sql:
        original, target = _parse(original_sql), _parse(target_sql)
        candidates.extend(_diff_candidates(schema, original, target, rules))
        candidates.extend(_having_candidates(
            schema, [original, target], rules))
        mined = _mine_literals(schema, [original, target])
        candidates.extend(_literal_candidates(schema, mined, rules))
    candidates.extend(_generic_candidates(schema))
    deduped, seen = [], set()
    for pattern, rows in candidates:
        key = repr(sorted((t, [tuple(r) for r in rs])
                          for t, rs in rows.items()))
        if key in seen:
            continue
        seen.add(key)
        deduped.append((pattern, rows))
    return deduped[:MAX_CANDIDATES]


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
    for pattern, rows in candidate_databases(schema, original_sql,
                                             target_sql):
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
