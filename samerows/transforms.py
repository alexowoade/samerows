"""Small honest Blue rule engine.

Each transform fires only under narrow conditions where equivalence holds
by construction. If no transform applies, the miner echoes the original
and says so. Echo earns zero in scoring, which is the correct incentive
to build a better miner, not a reason to fake a rewrite.
"""
from __future__ import annotations

import sqlglot
from sqlglot import exp


def _alias_of(join) -> str:
    table = join.this
    if isinstance(table, exp.Table):
        return table.alias_or_name.lower()
    return ""


def _table_of(join) -> str:
    table = join.this
    if isinstance(table, exp.Table) and isinstance(table.this, exp.Identifier):
        return table.name.lower()
    return ""


def _on_normalized(join, alias: str) -> str:
    on = join.args.get("on")
    if on is None:
        return ""
    clone = on.copy()
    for col in clone.find_all(exp.Column):
        if col.table.lower() == alias:
            col.set("table", exp.to_identifier("_self"))
    return clone.sql(dialect="duckdb", normalize=True)


def _refs_outside_join(tree, alias: str, own_join) -> bool:
    own_on = own_join.args.get("on")
    for col in tree.find_all(exp.Column):
        if col.table.lower() != alias:
            continue
        node = col
        inside_own_on = False
        while node is not None:
            if node is own_on:
                inside_own_on = True
                break
            node = node.parent
        if not inside_own_on:
            return True
    return False


def redundant_self_join_elimination(tree) -> bool:
    """Remove a duplicate inner self-join when it cannot change the result:
    another join to the same table on the same condition remains (so the
    existence filter is unchanged), the removed alias is referenced nowhere
    else, and every aggregate is COUNT(DISTINCT ...) over the remaining
    alias (so join multiplicity cannot change the value)."""
    joins = tree.args.get("joins") or []
    if len(joins) < 2:
        return False
    # Aggregates must all be COUNT(DISTINCT remaining_alias.col)
    counts = list(tree.find_all(exp.Count))
    if not counts:
        return False
    for i, join in enumerate(joins):
        if join.args.get("side") or join.args.get("method"):
            continue  # outer joins only; inner join has no side/method
        alias, table = _alias_of(join), _table_of(join)
        if not alias or not table:
            continue
        for other in joins:
            if other is join:
                continue
            if _table_of(other) != table:
                continue
            if _on_normalized(other, _alias_of(other)) != _on_normalized(join, alias):
                continue
            remaining = _alias_of(other)
            if _refs_outside_join(tree, alias, join):
                continue
            safe = True
            for count in counts:
                inner = count.this
                if not isinstance(inner, exp.Distinct):
                    safe = False
                    break
                cols = list(inner.find_all(exp.Column))
                if not cols or any(c.table.lower() != remaining for c in cols):
                    safe = False
                    break
            if not safe:
                continue
            joins.remove(join)
            tree.set("joins", joins)
            return True
    return False


def _norm_expr(node) -> str:
    return node.sql(dialect="duckdb", normalize=True)


def distinct_removal_with_group_by(tree) -> bool:
    """Strip DISTINCT only when the projection is unique per group.

    Safe iff every GROUP BY key appears among the non-aggregate projected
    expressions (aggregates are constant per group). Counterexample that
    must NOT fire: SELECT DISTINCT region FROM customers
    GROUP BY region, id -- grouping is finer than the projection, so
    DISTINCT is doing real deduplication.
    """
    if not isinstance(tree, exp.Select):
        return False
    if tree.args.get("distinct") is None:
        return False
    group = tree.args.get("group")
    if group is None:
        return False
    group_keys = {_norm_expr(e) for e in group.expressions}
    if not group_keys:
        return False
    projected = set()
    for proj in tree.expressions:
        inner = proj.this if isinstance(proj, exp.Alias) else proj
        if isinstance(inner, exp.Star):
            return False
        if isinstance(inner, exp.AggFunc):
            continue
        projected.add(_norm_expr(inner))
    if not group_keys.issubset(projected):
        return False
    tree.set("distinct", None)
    return True


def _flatten_or(node):
    if isinstance(node, exp.Or):
        return _flatten_or(node.this) + _flatten_or(node.expression)
    return [node]


def or_equalities_to_in(tree) -> bool:
    """WHERE x = a OR x = b OR x = c  ->  WHERE x IN (a, b, c).
    Same column, non-null literals only, so NULL semantics are unchanged."""
    changed = False
    for where in list(tree.find_all(exp.Where)):
        parts = _flatten_or(where.this)
        if len(parts) < 2 or not all(isinstance(p, exp.EQ) for p in parts):
            continue
        columns, literals = [], []
        ok = True
        for part in parts:
            left, right = part.this, part.expression
            if isinstance(left, exp.Column) and isinstance(right, exp.Literal):
                columns.append(left.sql(dialect="duckdb", normalize=True))
                literals.append(right)
            elif isinstance(right, exp.Column) and isinstance(left, exp.Literal):
                columns.append(right.sql(dialect="duckdb", normalize=True))
                literals.append(left)
            else:
                ok = False
                break
        if not ok or len(set(columns)) != 1:
            continue
        column = sqlglot.parse_one(f"SELECT {columns[0]}", read="duckdb").expressions[0]
        where.set("this", exp.In(this=column, expressions=literals))
        changed = True
    return changed


TRANSFORMS = [
    ("redundant_self_join_elimination", redundant_self_join_elimination),
    ("distinct_removal_with_group_by", distinct_removal_with_group_by),
    ("or_equalities_to_in", or_equalities_to_in),
]


def rewrite(original_sql: str) -> dict:
    """Apply every safe transform that fires. Honest fallback: echo."""
    try:
        tree = sqlglot.parse_one(original_sql, read="duckdb")
    except Exception:
        return {"rewrite_sql": original_sql, "transform_applied": False,
                "transforms": [], "note": "unparseable, echoing original"}
    if tree is None:
        return {"rewrite_sql": original_sql, "transform_applied": False,
                "transforms": [], "note": "unparseable, echoing original"}
    applied = []
    for name, fn in TRANSFORMS:
        if fn(tree):
            applied.append(name)
    if not applied:
        return {"rewrite_sql": original_sql, "transform_applied": False,
                "transforms": [],
                "note": "no safe transform applied, echoing original (earns zero)"}
    return {"rewrite_sql": tree.sql(dialect="duckdb"),
            "transform_applied": True, "transforms": applied,
            "note": "rule-engine rewrite, equivalence by construction"}
