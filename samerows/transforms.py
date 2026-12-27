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



# --- Layer 4 transforms -------------------------------------------------
# Each returns True only under narrow equivalence-by-construction
# conditions. Anything outside the pattern is left for the miner's
# self-verifying search to reject, never guessed.

def _and_parts(node):
    if isinstance(node, exp.And):
        return _and_parts(node.this) + _and_parts(node.expression)
    return [node]


def _single_table(select):
    """(table_name, alias) if FROM is one plain table, else None."""
    from_ = select.args.get("from_")
    if from_ is None or select.args.get("joins"):
        return None
    table = from_.this
    if not isinstance(table, exp.Table) \
            or not isinstance(table.this, exp.Identifier):
        return None
    return table.name.lower(), table.alias_or_name.lower()


def _agg_name(node) -> str:
    return (node.sql_name() or "").upper() if isinstance(node, exp.AggFunc) else ""


def _retable(node, from_aliases: set[str], to_alias: str):
    """Copy of node with column table refs in from_aliases rewritten
    to to_alias, so aggregates from subqueries that aliased the same
    child table differently (orders o1 / orders o2) all reference the
    one alias the pre-aggregation FROM clause keeps."""
    clone = node.copy()
    for col in clone.find_all(exp.Column):
        if col.table.lower() in from_aliases:
            col.set("table", exp.to_identifier(to_alias))
    return clone


def correlated_scalar_decorrelation(tree) -> bool:
    """Correlated scalar aggregate subqueries -> one pre-aggregated
    LEFT JOIN. Solves the hero ORIGINAL_SQL natively.

    Pattern: SELECT outer_cols, (SELECT AGG(child.x) FROM child
    WHERE child.fk = outer.pk [AND child-only predicates]) AS a, ...
    FROM outer. All subqueries must share child table and correlation
    column. COUNT gets COALESCE(...,0) because a parent with no
    children counts 0, while SUM/AVG/MIN/MAX stay NULL, exactly as the
    scalar subquery returns. Extra child predicates move inside the
    aggregate as CASE WHEN, preserving their filtering per aggregate.
    """
    if not isinstance(tree, exp.Select):
        return False
    if any(tree.args.get(k) is not None for k in
           ("where", "group", "order", "limit", "distinct", "having")):
        return False
    outer = _single_table(tree)
    if outer is None:
        return False
    outer_table, outer_alias = outer
    child_table = child_alias = fk_col = outer_col = None
    agg_defs = []          # (alias, agg_sql_inside_preagg, is_count)
    new_projections = []
    for proj in tree.expressions:
        inner = proj.this if isinstance(proj, exp.Alias) else proj
        if isinstance(inner, exp.Column) \
                and inner.table.lower() in (outer_alias, outer_table, ""):
            new_projections.append(proj.sql(dialect="duckdb"))
            continue
        if not isinstance(inner, exp.Subquery) \
                or not isinstance(proj, exp.Alias):
            return False
        sub = inner.this
        if not isinstance(sub, exp.Select) or len(sub.expressions) != 1:
            return False
        if any(sub.args.get(k) is not None for k in
               ("group", "order", "limit", "distinct", "having")):
            return False
        child = _single_table(sub)
        if child is None:
            return False
        c_table, c_alias = child
        agg = sub.expressions[0]
        agg_alias = None
        if isinstance(agg, exp.Alias):
            agg, agg_alias = agg.this, agg.alias_or_name
        name = _agg_name(agg)
        if name not in ("SUM", "COUNT", "AVG", "MIN", "MAX"):
            return False
        where = sub.args.get("where")
        if where is None:
            return False
        correlation = None
        extra = []
        for part in _and_parts(where.this):
            matched = False
            if isinstance(part, exp.EQ):
                for a, b in ((part.this, part.expression),
                             (part.expression, part.this)):
                    if isinstance(a, exp.Column) and isinstance(b, exp.Column) \
                            and a.table.lower() in (c_alias, c_table) \
                            and b.table.lower() in (outer_alias, outer_table):
                        correlation = (a.name.lower(), b.name.lower())
                        matched = True
            if not matched:
                # Extra predicates may reference only the child table.
                tables = {c.table.lower() for c in part.find_all(exp.Column)}
                if not tables <= {c_alias, c_table, ""}:
                    return False
                extra.append(part)
        if correlation is None:
            return False
        if child_table is None:
            child_table, child_alias = c_table, c_alias
            fk_col, outer_col = correlation
        elif (c_table, correlation) != (child_table, (fk_col, outer_col)):
            return False
        alias = proj.alias_or_name.lower()
        arg = agg.this
        if extra and isinstance(arg, exp.Distinct):
            # COUNT(DISTINCT x) with an extra predicate cannot move
            # inside CASE: COUNT(CASE WHEN ... THEN DISTINCT x END)
            # is invalid SQL, and COUNT(DISTINCT CASE WHEN ... THEN
            # x END) counts a NULL bucket the original never sees in
            # some engines. Skip the transform rather than guess.
            return False
        # Normalize this subquery's child alias to the first one seen:
        # the pre-aggregation keeps a single FROM alias.
        agg = _retable(agg, {c_alias, c_table}, child_alias)
        arg = agg.this
        extra = [_retable(p, {c_alias, c_table}, child_alias)
                 for p in extra]
        if extra:
            cond = " AND ".join(
                p.sql(dialect="duckdb") for p in extra)
            case_arg = f"CASE WHEN {cond} THEN {arg.sql(dialect='duckdb')} END"
            if name == "COUNT" and isinstance(arg, exp.Star):
                agg_sql = f"COUNT(CASE WHEN {cond} THEN 1 END)"
            elif name == "AVG":
                # AVG over DECIMAL returns DOUBLE and accumulates in
                # plan order, so pre-aggregated AVG(CASE...) can
                # differ from correlated AVG by float rounding alone.
                # SUM over DECIMAL is exact; divide once at the end.
                agg_sql = (f"CAST(SUM({case_arg}) / "
                           f"NULLIF(COUNT({case_arg}), 0) AS DOUBLE)")
            else:
                agg_sql = f"{name}({case_arg})"
        elif name == "AVG":
            arg_sql = arg.sql(dialect="duckdb")
            agg_sql = (f"CAST(SUM({arg_sql}) / "
                       f"NULLIF(COUNT({arg_sql}), 0) AS DOUBLE)")
        else:
            agg_sql = agg.sql(dialect="duckdb")
        agg_defs.append((alias, agg_sql, name == "COUNT"))
        ref = f"_agg.{alias}"
        if name == "COUNT":
            ref = f"COALESCE({ref}, 0)"
        new_projections.append(f"{ref} AS {alias}")
    if not agg_defs:
        return False
    preagg_cols = ", ".join(f"{sql} AS {alias}"
                            for alias, sql, _ in agg_defs)
    rewritten = (
        f"SELECT {', '.join(new_projections)} "
        f"FROM {outer_table} {outer_alias} "
        f"LEFT JOIN (SELECT {fk_col}, {preagg_cols} FROM {child_table} "
        f"{child_alias} GROUP BY {fk_col}) _agg "
        f"ON _agg.{fk_col} = {outer_alias}.{outer_col}")
    new_tree = sqlglot.parse_one(rewritten, read="duckdb")
    tree.set("expressions", new_tree.expressions)
    tree.set("from_", new_tree.args.get("from_"))
    tree.set("joins", new_tree.args.get("joins"))
    return True


def preaggregation_before_join(tree) -> bool:
    """Dim JOIN fact GROUP BY dim-cols -> dim JOIN (fact pre-aggregated
    by fk). Aggregates must be over fact columns only; fact-only WHERE
    predicates move inside the pre-aggregation, dim predicates stay.
    AVG is excluded: average of per-group averages is not the average,
    and here it would need SUM/COUNT decomposition to stay exact.
    """
    if not isinstance(tree, exp.Select):
        return False
    joins = tree.args.get("joins") or []
    if len(joins) != 1 or tree.args.get("distinct") is not None:
        return False
    join = joins[0]
    if join.args.get("side") or join.args.get("method"):
        return False
    from_ = tree.args.get("from_")
    dim = from_.this if from_ else None
    fact = join.this
    if not isinstance(dim, exp.Table) or not isinstance(fact, exp.Table):
        return False
    dim_alias = dim.alias_or_name.lower()
    fact_alias = fact.alias_or_name.lower()
    on = join.args.get("on")
    if on is None or not isinstance(on, exp.EQ):
        return False
    fk_col = dim_col = None
    for a, b in ((on.this, on.expression), (on.expression, on.this)):
        if isinstance(a, exp.Column) and isinstance(b, exp.Column) \
                and a.table.lower() == fact_alias \
                and b.table.lower() == dim_alias:
            fk_col, dim_col = a.name.lower(), b.name.lower()
    if fk_col is None:
        return False
    group = tree.args.get("group")
    if group is None:
        return False
    group_cols = []
    for expr in group.expressions:
        if not isinstance(expr, exp.Column) \
                or expr.table.lower() != dim_alias:
            return False
        group_cols.append(expr.name.lower())
    agg_defs, projections = [], []
    for proj in tree.expressions:
        inner = proj.this if isinstance(proj, exp.Alias) else proj
        alias = proj.alias_or_name.lower() if isinstance(proj, exp.Alias) \
            else None
        if isinstance(inner, exp.Column) \
                and inner.table.lower() == dim_alias:
            projections.append(proj.sql(dialect="duckdb"))
            continue
        name = _agg_name(inner)
        if name not in ("SUM", "COUNT", "MIN", "MAX") or not alias:
            return False
        tables = {c.table.lower() for c in inner.find_all(exp.Column)}
        if not tables <= {fact_alias, ""}:
            return False
        agg_defs.append((alias, inner.sql(dialect="duckdb")))
        # Outer query still groups by dim columns, and several dim
        # rows can share a group, so re-aggregate the pre-aggregated
        # values: SUM/COUNT sum, MIN/MAX take min/max. Exact because
        # the inner groups partition the fact rows by fk.
        if name == "COUNT":
            # SUM of counts, cast back: COUNT returns BIGINT, SUM of
            # BIGINT is HUGEINT and schema equality would reject it.
            projections.append(f"CAST(SUM(_agg.{alias}) AS BIGINT) AS {alias}")
        elif name == "SUM":
            projections.append(f"SUM(_agg.{alias}) AS {alias}")
        else:
            projections.append(f"{name}(_agg.{alias}) AS {alias}")
    if not agg_defs:
        return False
    fact_where, dim_where = [], []
    where = tree.args.get("where")
    if where is not None:
        for part in _and_parts(where.this):
            tables = {c.table.lower() for c in part.find_all(exp.Column)}
            if tables <= {fact_alias, ""}:
                fact_where.append(part.sql(dialect="duckdb"))
            elif tables <= {dim_alias, ""}:
                dim_where.append(part.sql(dialect="duckdb"))
            else:
                return False
    having = tree.args.get("having")
    if having is not None:
        return False
    preagg_where = f" WHERE {' AND '.join(fact_where)}" if fact_where else ""
    outer_where = f" WHERE {' AND '.join(dim_where)}" if dim_where else ""
    group_sql = ", ".join(f"{dim_alias}.{c}" for c in group_cols)
    order = tree.args.get("order")
    order_sql = f" {order.sql(dialect='duckdb')}" if order else ""
    limit = tree.args.get("limit")
    limit_sql = f" {limit.sql(dialect='duckdb')}" if limit else ""
    rewritten = (
        f"SELECT {', '.join(projections)} FROM {dim.name.lower()} {dim_alias} "
        f"JOIN (SELECT {fk_col}, "
        f"{', '.join(f'{sql} AS {a}' for a, sql in agg_defs)} "
        f"FROM {fact.name.lower()} {fact_alias}{preagg_where} "
        f"GROUP BY {fk_col}) _agg ON _agg.{fk_col} = {dim_alias}.{dim_col}"
        f"{outer_where} GROUP BY {group_sql}{order_sql}{limit_sql}")
    new_tree = sqlglot.parse_one(rewritten, read="duckdb")
    for key in ("expressions", "from_", "joins", "where", "group",
                "order", "limit"):
        tree.set(key, new_tree.args.get(key))
    return True


def union_all_branch_merge(tree) -> bool:
    """UNION ALL branches differing only by WHERE col='literal' and a
    literal projection -> single pass GROUP BY col, with the domain
    filter preserved as WHERE col IN (...). Dropping that filter was
    the Layer 1 benchmark bug; it is never dropped here.
    """
    if not isinstance(tree, exp.Union) or tree.args.get("distinct"):
        return False
    branches = [tree.this, tree.expression]
    if not all(isinstance(b, exp.Select) for b in branches):
        return False
    parsed = []
    for branch in branches:
        where = branch.args.get("where")
        if where is None:
            return False
        domain = None
        rest = []
        for part in _and_parts(where.this):
            if isinstance(part, exp.EQ) and isinstance(part.this, exp.Column) \
                    and isinstance(part.expression, exp.Literal) \
                    and part.expression.is_string:
                if domain is not None:
                    return False
                domain = (part.this, part.expression.name)
            else:
                rest.append(part.sql(dialect="duckdb", normalize=True))
        if domain is None:
            return False
        parsed.append((branch, domain, rest))
    (b1, (col1, lit1), rest1), (b2, (col2, lit2), rest2) = parsed
    if lit1 == lit2:
        # Same literal in both branches: UNION ALL preserves both
        # copies of every row; GROUP BY would silently deduplicate.
        return False
    # The projected literal must be the branch's own filter literal.
    # A branch projecting 'tier_a' under WHERE status='paid' would
    # otherwise be rewritten to output 'paid'. Positions must align:
    # wherever one branch projects a literal, the other must too, and
    # each must equal its branch literal.
    for branch, lit in ((b1, lit1), (b2, lit2)):
        for proj in branch.expressions:
            inner = proj.this if isinstance(proj, exp.Alias) else proj
            if isinstance(inner, exp.Literal) \
                    and not (inner.is_string and inner.name == lit):
                return False
    for p1, p2 in zip(b1.expressions, b2.expressions):
        i1 = p1.this if isinstance(p1, exp.Alias) else p1
        i2 = p2.this if isinstance(p2, exp.Alias) else p2
        if isinstance(i1, exp.Literal) != isinstance(i2, exp.Literal):
            return False
    if col1.sql(dialect="duckdb", normalize=True) != \
            col2.sql(dialect="duckdb", normalize=True) or rest1 != rest2:
        return False
    def shape(branch):
        out = []
        for proj in branch.expressions:
            inner = proj.this if isinstance(proj, exp.Alias) else proj
            if isinstance(inner, exp.Literal):
                out.append("<literal>")
            else:
                out.append(inner.sql(dialect="duckdb", normalize=True))
        from_ = branch.args.get("from_")
        joins = branch.args.get("joins") or []
        group = branch.args.get("group")
        return (out,
                from_.sql(dialect="duckdb", normalize=True) if from_ else "",
                [j.sql(dialect="duckdb", normalize=True) for j in joins],
                group.sql(dialect="duckdb", normalize=True) if group else "")
    if shape(b1) != shape(b2):
        return False
    col_sql = col1.sql(dialect="duckdb")
    projections = []
    for proj in b1.expressions:
        inner = proj.this if isinstance(proj, exp.Alias) else proj
        if isinstance(inner, exp.Literal):
            alias = proj.alias_or_name if isinstance(proj, exp.Alias) else "status"
            projections.append(f"{col_sql} AS {alias}")
        else:
            projections.append(proj.sql(dialect="duckdb"))
    from_sql = b1.args["from_"].sql(dialect="duckdb")
    joins_sql = " ".join(j.sql(dialect="duckdb")
                         for j in (b1.args.get("joins") or []))
    group = b1.args.get("group")
    group_cols = [e.sql(dialect="duckdb") for e in group.expressions] \
        if group else []
    where_parts = rest1 + [
        f"{col_sql} IN ('{lit1.replace(chr(39), chr(39) * 2)}', "
        f"'{lit2.replace(chr(39), chr(39) * 2)}')"]
    rewritten = (
        f"SELECT {', '.join(projections)} {from_sql} {joins_sql} "
        f"WHERE {' AND '.join(where_parts)} "
        f"GROUP BY {', '.join(group_cols + [col_sql])}")
    new_tree = sqlglot.parse_one(rewritten, read="duckdb")
    # Mutate the Union node into the merged Select in place.
    tree.__class__ = exp.Select
    tree.args = dict(new_tree.args)
    return True


def having_to_where_pushdown(tree) -> bool:
    """HAVING predicates on GROUP BY keys only -> WHERE. Aggregate
    predicates stay in HAVING. Filtering groups by their key before
    grouping returns the same groups."""
    if not isinstance(tree, exp.Select):
        return False
    having = tree.args.get("having")
    group = tree.args.get("group")
    if having is None or group is None:
        return False
    group_keys = {_norm_expr(e) for e in group.expressions}
    move, keep = [], []
    for part in _and_parts(having.this):
        if list(part.find_all(exp.AggFunc)):
            keep.append(part)
        elif all(_norm_expr(c) in group_keys
                 for c in part.find_all(exp.Column)):
            move.append(part)
        else:
            keep.append(part)
    if not move:
        return False
    where = tree.args.get("where")
    combined = move + ([where.this] if where is not None else [])
    combined_sql = " AND ".join(
        f"({p.sql(dialect='duckdb')})" for p in combined)
    tree.set("where", exp.Where(
        this=sqlglot.parse_one(
            f"SELECT * FROM t WHERE {combined_sql}",
            read="duckdb").args["where"].this))
    if keep:
        keep_sql = " AND ".join(f"({p.sql(dialect='duckdb')})" for p in keep)
        tree.set("having", exp.Having(
            this=sqlglot.parse_one(
                f"SELECT a FROM t GROUP BY a HAVING {keep_sql}",
                read="duckdb").args["having"].this))
    else:
        tree.set("having", None)
    return True


def _not_null_columns(ddl) -> set[tuple[str, str]]:
    """(table, column) pairs declared NOT NULL or PRIMARY KEY in DDL."""
    out = set()
    for stmt in ddl or []:
        tree = sqlglot.parse_one(stmt, read="duckdb")
        if tree is None or not isinstance(tree.this, exp.Schema):
            continue
        table = tree.this.this.name.lower()
        for col_def in tree.this.expressions:
            if not isinstance(col_def, exp.ColumnDef):
                continue
            for constraint in col_def.args.get("constraints") or []:
                kind = constraint.args.get("kind")
                if isinstance(kind, (exp.NotNullColumnConstraint,
                                     exp.PrimaryKeyColumnConstraint)):
                    out.add((table, col_def.name.lower()))
    return out


def in_to_exists(tree, ddl=None) -> bool:
    """WHERE x IN (SELECT y FROM t [WHERE ...]) -> EXISTS correlated.
    Filtering equivalence holds even with NULLs: IN yields TRUE only
    on a match, NULL/FALSE otherwise, and WHERE keeps only TRUE.
    NOT IN -> NOT EXISTS only when DDL proves both x and y NOT NULL,
    because NULLs make NOT IN and NOT EXISTS disagree.
    """
    changed = False
    not_null = _not_null_columns(ddl)
    for node in list(tree.find_all(exp.In)):
        sub = node.args.get("query") or node.args.get("field")
        if sub is None:
            # sqlglot stores the subquery in expressions for some forms
            exprs = node.expressions
            sub = exprs[0] if len(exprs) == 1 else None
        if not isinstance(sub, exp.Subquery):
            continue
        inner = sub.this
        if not isinstance(inner, exp.Select) or len(inner.expressions) != 1:
            continue
        if any(inner.args.get(k) is not None for k in
               ("group", "order", "limit", "distinct", "having")):
            continue
        child = _single_table(inner)
        if child is None:
            continue
        c_table, c_alias = child
        y = inner.expressions[0]
        if isinstance(y, exp.Alias):
            y = y.this
        if not isinstance(y, exp.Column):
            continue
        x = node.this
        if not isinstance(x, exp.Column):
            continue
        parent = node.parent
        negated = isinstance(parent, exp.Not)
        if negated:
            # Resolve alias / unqualified column to its table for the
            # NOT NULL proof; unqualified only when one outer table.
            alias_map = {}
            for tbl in tree.find_all(exp.Table):
                if isinstance(tbl.this, exp.Identifier):
                    alias_map[tbl.alias_or_name.lower()] = tbl.name.lower()
            x_table = alias_map.get(x.table.lower(), x.table.lower())
            if not x_table:
                outer_tables = {v for v in alias_map.values()
                                if v != c_table}
                x_table = outer_tables.pop() if len(outer_tables) == 1 else ""
            if (x_table, x.name.lower()) not in not_null \
                    or (c_table, y.name.lower()) not in not_null:
                continue
        extra = inner.args.get("where")
        cond = f"{c_alias}.{y.name.lower()} = {x.sql(dialect='duckdb')}"
        if extra is not None:
            cond += f" AND ({extra.this.sql(dialect='duckdb')})"
        exists_sql = (f"EXISTS (SELECT 1 FROM {c_table} {c_alias} "
                      f"WHERE {cond})")
        replacement = sqlglot.parse_one(
            f"SELECT * FROM t WHERE {exists_sql}",
            read="duckdb").args["where"].this
        if negated:
            parent.set("this", replacement)
        else:
            node.replace(replacement)
        changed = True
    return changed


TRANSFORMS = [
    ("correlated_scalar_decorrelation", correlated_scalar_decorrelation),
    ("preaggregation_before_join", preaggregation_before_join),
    ("union_all_branch_merge", union_all_branch_merge),
    ("redundant_self_join_elimination", redundant_self_join_elimination),
    ("distinct_removal_with_group_by", distinct_removal_with_group_by),
    ("having_to_where_pushdown", having_to_where_pushdown),
    ("or_equalities_to_in", or_equalities_to_in),
    ("in_to_exists", in_to_exists),
]


def _apply(fn, tree, ddl):
    try:
        return fn(tree, ddl)
    except TypeError:
        return fn(tree)


def candidates(original_sql: str, ddl=None) -> list[dict]:
    """Candidate rewrites: each transform alone, then all combined.
    The miner's self-verifying search scores these in its own sandbox
    and submits only the lowest-work survivor."""
    out, seen = [], set()
    for name, fn in TRANSFORMS:
        tree = sqlglot.parse_one(original_sql, read="duckdb")
        if tree is not None and _apply(fn, tree, ddl):
            sql = tree.sql(dialect="duckdb")
            if sql not in seen:
                seen.add(sql)
                out.append({"rewrite_sql": sql, "transforms": [name]})
    tree = sqlglot.parse_one(original_sql, read="duckdb")
    if tree is not None:
        applied = [name for name, fn in TRANSFORMS
                   if _apply(fn, tree, ddl)]
        if applied:
            sql = tree.sql(dialect="duckdb")
            if sql not in seen:
                out.append({"rewrite_sql": sql, "transforms": applied})
    return out


def rewrite(original_sql: str, ddl=None) -> dict:
    """Apply every safe transform that fires. Honest fallback: echo.
    Window-function dedup is deliberately absent: replacing a
    max-per-group self-join with ROW_NUMBER()=1 changes tie behaviour
    (all tied maxima vs one arbitrary row), so it is not equivalence
    by construction and the miner will not fake it."""
    try:
        tree = sqlglot.parse_one(original_sql, read="duckdb")
    except Exception:
        return {"rewrite_sql": original_sql, "transform_applied": False,
                "transforms": [], "note": "unparseable, echoing original"}
    if tree is None:
        return {"rewrite_sql": original_sql, "transform_applied": False,
                "transforms": [], "note": "unparseable, echoing original"}
    applied = [name for name, fn in TRANSFORMS if _apply(fn, tree, ddl)]
    if not applied:
        return {"rewrite_sql": original_sql, "transform_applied": False,
                "transforms": [],
                "note": "no safe transform applied, echoing original (earns zero)"}
    return {"rewrite_sql": tree.sql(dialect="duckdb"),
            "transform_applied": True, "transforms": applied,
            "note": "rule-engine rewrite, equivalence by construction"}
