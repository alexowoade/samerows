"""Deterministic hidden-database generator, schema-agnostic.

Same seed, same databases, on every validator. That property is what
lets honest validators with identical local state derive identical weights.

Backwards compatibility: generate_databases(seed, count) with no
ddl/histograms returns the original demo-schema databases byte for
byte (empty, edge with region_x, Zipf-skewed random), and so does
passing the demo DDL explicitly without histograms. Any other DDL,
or any histograms, takes the generic path:

  database 0: empty tables (DDL only)
  database 1: edge rows per table (boundary-ish values, a NULL in
              each nullable column, children attached to the first
              parent so later parents are orphans)
  database 2+: seeded Zipf-skewed rows respecting PRIMARY KEY,
              UNIQUE, NOT NULL, REFERENCES and simple CHECKs
              (col op literal / IN list / BETWEEN, clamped; see
              red_engine.check_rules). Cross-column or function
              CHECKs are best effort only.

Histograms are aggregate-only and shape the skewed databases:
distinct_count caps the value pool, null_fraction (or
null_count/row_count) sets NULL probability on nullable columns,
min/max bound numeric/date values, buckets are sampled by count,
row_count scales a table's row count (capped at 800 so setup stays
cheap; the cap is a documented limit, not a silent claim of full
scale). Accepted shapes:

  {table: {column: {distinct_count, null_fraction, null_count,
                     row_count, min, max, mean,
                     buckets: [{lo,hi,count} | {lower,upper,count} |
                               {min,max,count} | [lo,hi,count]]}}}
  [{table, column, ...same stats...}, ...]   (list form)

Row-shaped keys anywhere (rows/records/data/samples/values/...)
are rejected via samerows.zero_pii before any generation: zero row
data ever enters. Malformed aggregate values are ignored/clamped
rather than trusted.
"""
from __future__ import annotations

import datetime
import math
import random

from .red_engine import (
    check_rules, clamp_value, is_bool_type, is_date_type, is_float_type,
    is_int_type, is_string_type, is_timestamp_type, parse_ddl,
)
from .tasks import DDL
from .zero_pii import reject_row_data_keys

MAX_TABLE_ROWS = 800


# --- legacy demo path (byte-identical to the original generator) -----

def _insert_customers(rows: list[tuple[int, str]]) -> list[str]:
    return [
        f"INSERT INTO customers VALUES ({cid}, '{region}')"
        for cid, region in rows
    ]


def _insert_orders(rows: list[tuple[int, int, float, str]]) -> list[str]:
    return [
        f"INSERT INTO orders VALUES ({oid}, {cid}, {amount!r}, '{status}')"
        for oid, cid, amount, status in rows
    ]


def _legacy_demo_databases(seed: int, count: int) -> list[list[str]]:
    rng = random.Random(seed)
    databases: list[list[str]] = [list(DDL)]
    if count == 1:
        return databases
    edge_customers = [(1, "region_x"), (2, "region_x"), (3, "region_y")]
    edge_orders = [
        (1, 2, 0.0, "paid"),          # boundary amount
        (2, 2, 0.0, "paid"),          # duplicate amount and status
        (3, 3, 999999.99, "open"),    # large boundary amount
        (4, 3, -50.0, "paid"),        # negative amount (refund-shaped)
    ]
    databases.append(list(DDL) + _insert_customers(edge_customers)
                     + _insert_orders(edge_orders))
    while len(databases) < count:
        n_customers = rng.randint(20, 60)
        customers = [
            (cid, f"region_{rng.randint(0, 4)}")
            for cid in range(1, n_customers + 1)
        ]
        n_orders = rng.randint(200, 800)
        orders = []
        for oid in range(1, n_orders + 1):
            # Skew: 80% of orders land on the first 5 customers.
            if rng.random() < 0.8:
                cid = rng.randint(1, min(5, n_customers))
            else:
                cid = rng.randint(1, n_customers)
            amount = round(rng.choice([0.0, 0.5, 9.99, rng.uniform(0, 500)]), 2)
            status = rng.choice(["paid", "paid", "open", "void"])
            orders.append((oid, cid, amount, status))
        databases.append(list(DDL) + _insert_customers(customers)
                         + _insert_orders(orders))
    return databases[:count]


# --- histogram normalization -------------------------------------------

def _as_number(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return value  # string min/max/bucket bound, kept as-is
    return None


def _normalize_buckets(raw) -> list[tuple]:
    """[(lo, hi, count)] from dict or [lo, hi, count] bucket forms."""
    buckets = []
    if not isinstance(raw, list):
        return buckets
    for bucket in raw:
        if isinstance(bucket, dict):
            lo = next((bucket[k] for k in ("lo", "lower", "min")
                       if k in bucket), None)
            hi = next((bucket[k] for k in ("hi", "upper", "max")
                       if k in bucket), None)
            count = bucket.get("count", 1)
        elif isinstance(bucket, (list, tuple)) and len(bucket) >= 2:
            lo, hi = bucket[0], bucket[1]
            count = bucket[2] if len(bucket) > 2 else 1
        else:
            continue
        count = _as_number(count)
        if not isinstance(count, (int, float)) or count <= 0:
            continue
        buckets.append((_as_number(lo), _as_number(hi), float(count)))
    return buckets


def normalize_histograms(histograms) -> dict[str, dict[str, dict]]:
    """{table: {column: stats}} lowercased, row-data keys rejected."""
    if histograms is None:
        return {}
    reject_row_data_keys(histograms)
    entries: list[tuple[str, str, dict]] = []
    if isinstance(histograms, dict):
        for table, columns in histograms.items():
            if not isinstance(columns, dict):
                raise ValueError(
                    f"histograms[{table!r}] must be an object")
            for column, stats in columns.items():
                if not isinstance(stats, dict):
                    raise ValueError(
                        f"histograms[{table!r}][{column!r}] must be "
                        "an object")
                entries.append((str(table).lower(),
                                str(column).lower(), stats))
    elif isinstance(histograms, list):
        for entry in histograms:
            if not isinstance(entry, dict) \
                    or "table" not in entry or "column" not in entry:
                raise ValueError(
                    "histogram list entries need table and column keys")
            stats = {k: v for k, v in entry.items()
                     if k not in ("table", "column")}
            entries.append((str(entry["table"]).lower(),
                            str(entry["column"]).lower(), stats))
    else:
        raise ValueError("histograms must be an object or a list")
    out: dict[str, dict[str, dict]] = {}
    for table, column, stats in entries:
        clean = {}
        distinct = _as_number(stats.get("distinct_count"))
        if isinstance(distinct, (int, float)) and distinct >= 1:
            clean["distinct_count"] = int(distinct)
        fraction = _as_number(stats.get("null_fraction"))
        if not isinstance(fraction, (int, float)):
            null_count = _as_number(stats.get("null_count"))
            row_count = _as_number(stats.get("row_count"))
            if isinstance(null_count, (int, float)) \
                    and isinstance(row_count, (int, float)) \
                    and row_count > 0:
                fraction = null_count / row_count
        if isinstance(fraction, (int, float)):
            clean["null_fraction"] = min(1.0, max(0.0, float(fraction)))
        row_count = _as_number(stats.get("row_count"))
        if isinstance(row_count, (int, float)) and row_count >= 1:
            clean["row_count"] = int(row_count)
        for key in ("min", "max", "mean"):
            value = _as_number(stats.get(key))
            if value is not None:
                clean[key] = value
        buckets = _normalize_buckets(stats.get("buckets"))
        if buckets:
            clean["buckets"] = buckets
        out.setdefault(table, {})[column] = clean
    return out


# --- generic generation --------------------------------------------------

def _literal(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


def _inserts(table: str, rows: list[list],
             self_referencing: bool = False) -> list[str]:
    # Self-referencing rows go one per statement: DuckDB checks the
    # FK against the table as of statement start, so a manager row
    # in the same multi-row INSERT is not yet visible.
    size = 1 if self_referencing else 100
    statements = []
    for start in range(0, len(rows), size):
        chunk = rows[start:start + size]
        values = ", ".join(
            "(" + ", ".join(_literal(v) for v in row) + ")"
            for row in chunk)
        statements.append(f'INSERT INTO "{table}" VALUES {values}')
    return statements


def _zipf_index(rng: random.Random, size: int) -> int:
    """Index in [0, size) with Zipf (1/(i+1)) skew toward 0."""
    if size <= 1:
        return 0
    weights = [1.0 / (i + 1) for i in range(size)]
    return rng.choices(range(size), weights=weights)[0]


def _decimal_scale(type_name: str) -> int | None:
    if "DECIMAL" in type_name.upper() or "NUMERIC" in type_name.upper():
        inside = type_name[type_name.find("(") + 1:type_name.rfind(")")]
        parts = [p.strip() for p in inside.split(",")]
        if len(parts) == 2 and parts[1].isdigit():
            return int(parts[1])
    return None


def _coerce(col, value):
    if value is None or isinstance(value, bool):
        return value
    if is_int_type(col["type"]) and isinstance(value, (int, float)):
        return int(round(value))
    if is_float_type(col["type"]) and isinstance(value, (int, float)):
        scale = _decimal_scale(col["type"])
        return round(float(value), scale if scale is not None else 2)
    return value


def _numeric_bounds(col, stats, rules, table):
    lo = stats.get("min") if isinstance(stats.get("min"), (int, float)) \
        else None
    hi = stats.get("max") if isinstance(stats.get("max"), (int, float)) \
        else None
    rule = rules.get(table, {}).get(col["name"], {})
    for key, is_lo in (("lo", True), ("hi", False)):
        if key in rule and isinstance(rule[key][0], (int, float)):
            bound, inclusive = rule[key]
            step = 1 if is_int_type(col["type"]) else 0.01
            adjusted = bound if inclusive else bound + (step if is_lo
                                                        else -step)
            if is_lo:
                lo = adjusted if lo is None else max(lo, adjusted)
            else:
                hi = adjusted if hi is None else min(hi, adjusted)
    if lo is not None and hi is not None and hi < lo:
        hi = lo
    return lo, hi


def _pool_value(rng, schema, table, col, stats, rules, index):
    """One pool member; index varies string/date/uuid domains."""
    type_name = col["type"]
    rule = rules.get(table, {}).get(col["name"], {})
    if "in" in rule and rule["in"]:
        return rule["in"][index % len(rule["in"])]
    if "eq" in rule:
        return rule["eq"]
    buckets = stats.get("buckets") or []
    if buckets:
        total = sum(count for _, _, count in buckets)
        pick = rng.random() * total
        lo = hi = None
        for b_lo, b_hi, count in buckets:
            pick -= count
            lo, hi = b_lo, b_hi
            if pick <= 0:
                break
        if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
            value = rng.uniform(min(lo, hi), max(lo, hi))
            return _coerce(col, clamp_value(schema, table, col, value,
                                            rules))
        # String/date buckets: the bound itself is the domain value.
        value = lo if lo is not None else hi
        if value is not None:
            return _coerce(col, clamp_value(schema, table, col, value,
                                            rules))
    if is_bool_type(type_name):
        return index % 2 == 0
    if is_int_type(type_name) or is_float_type(type_name):
        lo, hi = _numeric_bounds(col, stats, rules, table)
        if lo is None and hi is None:
            mean = stats.get("mean")
            if isinstance(mean, (int, float)):
                lo, hi = mean - abs(mean) / 2 - 1, mean + abs(mean) / 2 + 1
            elif is_int_type(type_name):
                lo, hi = 0, 9
            else:
                lo, hi = 0.0, 500.0
        elif lo is None:
            lo = hi - (10 if is_int_type(type_name) else 100.0)
        elif hi is None:
            hi = lo + (10 if is_int_type(type_name) else 100.0)
        if is_int_type(type_name):
            value = rng.randint(int(math.ceil(lo)), int(math.floor(hi))) \
                if math.floor(hi) >= math.ceil(lo) else int(round(lo))
        else:
            value = rng.uniform(lo, hi)
        return _coerce(col, clamp_value(schema, table, col, value, rules))
    if is_date_type(type_name) or is_timestamp_type(type_name):
        start = datetime.date(2026, 1, 1)
        end = start + datetime.timedelta(days=364)
        for key, is_lo in (("min", True), ("max", False)):
            raw = stats.get(key)
            if isinstance(raw, str):
                try:
                    parsed = datetime.date.fromisoformat(raw[:10])
                    if is_lo:
                        start = parsed
                    else:
                        end = parsed
                except ValueError:
                    pass
        if end < start:
            end = start
        span = (end - start).days
        day = start + datetime.timedelta(
            days=rng.randint(0, span) if span else 0)
        text = day.isoformat()
        if is_timestamp_type(type_name):
            text += " 00:00:00"
        return clamp_value(schema, table, col, text, rules)
    # String-like domain.
    lo, hi = stats.get("min"), stats.get("max")
    if isinstance(lo, str) and index == 0:
        return clamp_value(schema, table, col, lo, rules)
    if isinstance(hi, str) and index == 1:
        return clamp_value(schema, table, col, hi, rules)
    return clamp_value(schema, table, col, f"{col['name']}_{index}",
                       rules)


def _value_pool(rng, schema, table, col, stats, rules, n_rows):
    """Distinct-value pool sized by histogram distinct_count.

    Without a histogram: small skewed domains (5 strings, 10 ints,
    20 floats, both bools, 28 dates). With distinct_count D the
    pool is min(D, n_rows) members (at least 1), so D=2 vs D=40 is
    a measurable difference in generated data."""
    if is_bool_type(col["type"]):
        default_size = 2
    elif is_string_type(col["type"]):
        default_size = 5
    elif is_int_type(col["type"]):
        default_size = 10
    elif is_date_type(col["type"]) or is_timestamp_type(col["type"]):
        default_size = 28
    else:
        default_size = 20
    distinct = stats.get("distinct_count")
    size = min(distinct, max(n_rows, 1)) if distinct else default_size
    size = max(1, min(size, max(n_rows, 1)))
    pool, seen = [], set()
    for index in range(size):
        value = _pool_value(rng, schema, table, col, stats, rules, index)
        # Numeric pools can collide by chance; nudge within bounds
        # so distinct_count is honoured as closely as the domain
        # allows (a 3-value CHECK IN list caps it honestly).
        attempts = 0
        while repr(value) in seen and attempts < 5:
            attempts += 1
            value = _pool_value(rng, schema, table, col, stats, rules,
                                index + attempts * size)
        if repr(value) not in seen:
            seen.add(repr(value))
            pool.append(value)
    return pool or [None]


def _unique_value(schema, table, col, stats, rules, n):
    """Sequential PK/UNIQUE value, CHECK-clamped, histogram-aware
    only for its floor (min) so uniqueness is never traded away."""
    type_name = col["type"]
    if is_bool_type(type_name):
        value = n % 2 == 1
    elif is_int_type(type_name):
        floor = stats.get("min")
        start = int(math.ceil(floor)) if isinstance(floor, (int, float)) \
            else 1
        value = start + n - 1
    elif is_float_type(type_name):
        floor = stats.get("min")
        start = float(floor) if isinstance(floor, (int, float)) else 1.0
        value = start + n - 1
    elif is_date_type(type_name) or is_timestamp_type(type_name):
        day = datetime.date(2026, 1, 1) + datetime.timedelta(days=n - 1)
        value = day.isoformat() + (" 00:00:00"
                                   if is_timestamp_type(type_name) else "")
    elif "UUID" in type_name.upper():
        value = f"00000000-0000-0000-0000-{n:012d}"
    else:
        value = f"{col['name']}_{n}"
    return _coerce(col, clamp_value(schema, table, col, value, rules,
                                    variant=n - 1))


def _edge_value(schema, table, col, stats, rules, n):
    """Boundary-ish edge value for row n (1-based) of the edge DB."""
    rule = rules.get(table, {}).get(col["name"], {})
    if "in" in rule and rule["in"]:
        return rule["in"][(n - 1) % len(rule["in"])]
    if col["pk"] or col["unique"]:
        return _unique_value(schema, table, col, stats, rules, n)
    if is_bool_type(col["type"]):
        return n % 2 == 1
    if is_int_type(col["type"]) or is_float_type(col["type"]):
        lo, hi = _numeric_bounds(col, stats, rules, table)
        candidates = [0, 1, -1]
        if lo is not None:
            candidates[0] = lo
        if hi is not None:
            candidates[2] = hi
        value = candidates[(n - 1) % len(candidates)]
        return _coerce(col, clamp_value(schema, table, col, value, rules))
    if is_date_type(col["type"]) or is_timestamp_type(col["type"]):
        text = f"2026-01-{n:02d}"
        if is_timestamp_type(col["type"]):
            text += " 00:00:00"
        return clamp_value(schema, table, col, text, rules)
    return clamp_value(schema, table, col, f"{col['name']}_{n - 1}", rules)


def _topo_tables(schema) -> list[str]:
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


def _row_counts(rng, schema, histograms, edge=False):
    referenced = {fk["ref_table"] for info in schema.values()
                  for fk in info["fks"]}
    counts = {}
    for table, info in schema.items():
        if edge:
            counts[table] = 3
            continue
        row_count = max(
            (s.get("row_count", 0)
             for s in histograms.get(table, {}).values()), default=0)
        if row_count:
            counts[table] = max(1, min(row_count, MAX_TABLE_ROWS))
        elif table in referenced:
            counts[table] = rng.randint(20, 60)
        elif info["fks"]:
            counts[table] = rng.randint(200, MAX_TABLE_ROWS)
        else:
            counts[table] = rng.randint(100, 400)
    return counts


def _build_rows(rng, schema, histograms, rules, counts, edge=False):
    rows_by_table: dict[str, list[list]] = {}
    for table in _topo_tables(schema):
        info = schema[table]
        n_rows = counts.get(table, 0)
        fk_by_col = {fk["column"]: fk for fk in info["fks"]}
        # One parent-row choice per referenced table per row, so
        # composite FKs stay consistent with a single parent row.
        pools = {}
        for col in info["columns"]:
            if col["pk"] or col["unique"] or col["name"] in fk_by_col:
                continue
            stats = histograms.get(table, {}).get(col["name"], {})
            pools[col["name"]] = _value_pool(
                rng, schema, table, col, stats, rules, n_rows) \
                if not edge else None
        rows = []
        for n in range(1, n_rows + 1):
            parent_choice: dict[str, int | None] = {}
            row = []
            for col in info["columns"]:
                stats = histograms.get(table, {}).get(col["name"], {})
                fk = fk_by_col.get(col["name"])
                nullable = not col["not_null"] and not col["pk"]
                # Draw for every nullable column so null_fraction
                # comparisons share the same rng stream shape.
                null_draw = rng.random() if nullable else 1.0
                if fk is not None and fk["ref_table"] != table:
                    ref = fk["ref_table"]
                    parents = rows_by_table.get(ref) or []
                    if ref not in parent_choice:
                        fraction = stats.get("null_fraction")
                        if edge and nullable and n == 2:
                            parent_choice[ref] = None
                        elif nullable and fraction is not None \
                                and null_draw < fraction:
                            parent_choice[ref] = None
                        elif not parents:
                            parent_choice[ref] = None if nullable else -1
                        elif edge:
                            parent_choice[ref] = 0  # orphans stay orphan
                        else:
                            parent_choice[ref] = _zipf_index(
                                rng, len(parents))
                    choice = parent_choice[ref]
                    if choice is None:
                        value = None
                    elif choice < 0 or not parents:
                        value = _unique_value(schema, table, col, stats,
                                              rules, 1)
                    else:
                        ref_cols = [c["name"] for c in
                                    schema[ref]["columns"]]
                        idx = ref_cols.index(fk["ref_column"]) \
                            if fk["ref_column"] in ref_cols else 0
                        value = parents[choice][idx]
                    row.append(value)
                elif fk is not None:
                    # Self-reference: earlier rows (or NULL / self).
                    if nullable and (n == 1 or (edge and n == 2)):
                        row.append(None)
                    elif rows:
                        ref_cols = [c["name"] for c in info["columns"]]
                        idx = ref_cols.index(fk["ref_column"]) \
                            if fk["ref_column"] in ref_cols else 0
                        choice = 0 if edge else _zipf_index(rng, len(rows))
                        row.append(rows[choice][idx])
                    else:
                        row.append(_unique_value(schema, table, col,
                                                 stats, rules, n))
                elif col["pk"] or col["unique"]:
                    row.append(_unique_value(schema, table, col, stats,
                                             rules, n))
                elif nullable and edge and n == 1:
                    row.append(None)  # edge DB exercises NULL paths
                elif nullable and stats.get("null_fraction") is not None \
                        and null_draw < stats["null_fraction"]:
                    row.append(None)
                elif edge:
                    row.append(_edge_value(schema, table, col, stats,
                                           rules, n))
                else:
                    pool = pools[col["name"]]
                    row.append(pool[_zipf_index(rng, len(pool))])
            rows.append(row)
        rows_by_table[table] = rows
    return rows_by_table


def _generic_databases(seed, count, ddl, histograms):
    schema = parse_ddl(ddl)
    if not schema:
        raise ValueError("ddl contains no CREATE TABLE statements")
    rules = check_rules(schema)
    rng = random.Random(seed)
    databases: list[list[str]] = [list(ddl)]
    if count == 1:
        return databases
    edge_counts = _row_counts(rng, schema, histograms, edge=True)
    edge_rows = _build_rows(rng, schema, histograms, rules,
                            edge_counts, edge=True)
    setup = list(ddl)
    for table in _topo_tables(schema):
        setup.extend(_inserts(
            table, edge_rows[table],
            self_referencing=any(
                fk["ref_table"] == table
                for fk in schema[table]["fks"])))
    databases.append(setup)
    while len(databases) < count:
        counts = _row_counts(rng, schema, histograms)
        rows = _build_rows(rng, schema, histograms, rules, counts)
        setup = list(ddl)
        for table in _topo_tables(schema):
            setup.extend(_inserts(
                table, rows[table],
                self_referencing=any(
                    fk["ref_table"] == table
                    for fk in schema[table]["fks"])))
        databases.append(setup)
    return databases[:count]


def generate_databases(seed: int, count: int = 3, ddl=None,
                       histograms=None) -> list[list[str]]:
    """Return `count` database setups (DDL + inserts) derived from seed.

    No ddl/histograms (or the demo DDL without histograms): the
    original demo databases, byte-identical. Otherwise generic
    schema-agnostic generation shaped by aggregate histograms.
    Database 0 is always empty tables; database 1 carries edge
    cases; the rest are seeded Zipf-skewed.
    """
    if count <= 0:
        return []
    normalized = normalize_histograms(histograms)
    if ddl is None and not normalized:
        return _legacy_demo_databases(seed, count)
    effective_ddl = list(ddl) if ddl is not None else list(DDL)
    if not normalized and parse_ddl(effective_ddl) == parse_ddl(DDL):
        return _legacy_demo_databases(seed, count)
    return _generic_databases(seed, count, effective_ddl, normalized)
