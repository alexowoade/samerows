"""Zero-PII input guards shared by the PR check and the gateway.

SameRows inputs are SQL text, CREATE TABLE schema DDL, and aggregate
column histograms. Row data must never enter: INSERT/COPY/etc. in a
schema payload, row-shaped keys anywhere in a JSON payload, and
non-SELECT query SQL are all rejected before any compute runs.
"""
from __future__ import annotations

import sqlglot
from sqlglot import exp

ROW_DATA_KEYS = {
    "rows", "row", "records", "record", "data", "samples", "sample",
    "sample_rows", "values", "raw", "raw_rows", "tuples", "examples",
    "row_data", "payload_rows",
}
HISTOGRAM_COLUMN_KEYS = {
    "distinct_count", "null_fraction", "null_count", "row_count",
    "min", "max", "mean", "buckets", "top_values_count",
}
HISTOGRAM_BUCKET_KEYS = {"lo", "hi", "count", "lower", "upper"}


def reject_row_data_keys(obj, where: str = "$") -> None:
    """Raise ValueError if any row-shaped key appears anywhere nested."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            if str(key).lower() in ROW_DATA_KEYS:
                raise ValueError(
                    f"row-data key {key!r} at {where}; SameRows accepts "
                    "schema DDL and aggregates only, never rows")
            reject_row_data_keys(value, f"{where}.{key}")
    elif isinstance(obj, list):
        for i, value in enumerate(obj):
            reject_row_data_keys(value, f"{where}[{i}]")


def parse_schema_ddl(statements) -> tuple[list[str], set[str]]:
    """Validate DDL statements: CREATE TABLE only, nothing else.

    Accepts a list of statement strings or one schema-file text.
    Returns (normalized DDL list, allowed table names).
    """
    if isinstance(statements, str):
        statements = [statements]
    ddl: list[str] = []
    allowed: set[str] = set()
    for text in statements or []:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("ddl entries must be non-empty strings")
        for stmt in sqlglot.parse(text, read="duckdb"):
            if stmt is None:
                continue
            if not isinstance(stmt, exp.Create) \
                    or not isinstance(stmt.this, exp.Schema):
                raise ValueError(
                    "schema must contain CREATE TABLE statements only; "
                    f"found {type(stmt).__name__} (INSERT/COPY/row data "
                    "is never accepted)")
            ddl.append(stmt.sql(dialect="duckdb"))
            allowed.add(stmt.this.this.name.lower())
    return ddl, allowed


def validate_query_sql(sql: str) -> None:
    """Query SQL must be a single SELECT-shaped statement."""
    try:
        statements = sqlglot.parse(sql, read="duckdb")
    except Exception as exc:
        raise ValueError(f"unparseable sql: {exc}") from exc
    if len(statements) != 1 or statements[0] is None:
        raise ValueError("sql must be a single statement")
    if not isinstance(statements[0], (exp.Select, exp.Union,
                                      exp.Intersect, exp.Except)):
        raise ValueError(
            f"sql must be a SELECT query, found "
            f"{type(statements[0]).__name__} (INSERT/COPY/UPDATE/DELETE/"
            "DDL are rejected: zero-PII, schema-only inputs)")


def validate_histograms(obj) -> dict:
    """Aggregate-only histograms; row-shaped or unknown keys rejected.

    Shape: {table: {column: {distinct_count, null_fraction, min, max,
    buckets: [{lo, hi, count}]}}}.
    """
    if not isinstance(obj, dict):
        raise ValueError("histograms must be a JSON object")
    reject_row_data_keys(obj)
    for table, columns in obj.items():
        if not isinstance(columns, dict):
            raise ValueError(f"histograms[{table!r}] must be an object")
        for column, stats in columns.items():
            if not isinstance(stats, dict):
                raise ValueError(
                    f"histograms[{table!r}][{column!r}] must be an object")
            unknown = set(stats) - HISTOGRAM_COLUMN_KEYS
            if unknown:
                raise ValueError(
                    f"histograms[{table!r}][{column!r}] has unknown keys "
                    f"{sorted(unknown)}; allowed: "
                    f"{sorted(HISTOGRAM_COLUMN_KEYS)}")
            for bucket in stats.get("buckets") or []:
                if not isinstance(bucket, dict) \
                        or set(bucket) - HISTOGRAM_BUCKET_KEYS:
                    raise ValueError(
                        f"histograms[{table!r}][{column!r}] buckets must "
                        f"use only {sorted(HISTOGRAM_BUCKET_KEYS)}")
    return obj
