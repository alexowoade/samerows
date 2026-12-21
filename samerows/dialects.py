"""Transpile DuckDB SQL to Postgres / Snowflake / BigQuery via sqlglot,
with explicit hazard flags for the places where a syntactic transpile
can silently change semantics.

A hazard is not a claim the rewrite is wrong; it is a named spot a
human (or a dialect-side verification run) must check before trusting
the transpiled SQL in production. SameRows verifies equivalence in
DuckDB only; nothing here verifies the target dialect.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import re

import sqlglot
from sqlglot import exp

SUPPORTED_DIALECTS = ("postgres", "snowflake", "bigquery")


@dataclass
class Hazard:
    code: str
    severity: str  # "high" | "medium" | "low"
    detail: str


@dataclass
class TranspileResult:
    dialect: str
    sql: str
    hazards: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"dialect": self.dialect, "sql": self.sql,
                "hazards": [asdict(h) for h in self.hazards]}


def _hazards(tree, dialect: str, source_sql: str = "") -> list[Hazard]:
    out: list[Hazard] = []

    def add(code, severity, detail):
        if not any(h.code == code for h in out):
            out.append(Hazard(code, severity, detail))

    for node in tree.walk():
        # Integer division: DuckDB `/` is floating division (7/2 = 3.5).
        # Postgres int/int truncates; sqlglot compensates by casting an
        # operand, which changes result type. Snowflake/BigQuery `/`
        # is floating, but BigQuery DIV() truncates if substituted.
        if isinstance(node, exp.Div):
            if dialect == "postgres":
                add("integer_division", "high",
                    "DuckDB / is floating division; Postgres integer/integer "
                    "truncates. sqlglot casts an operand to preserve the "
                    "value, which changes the result type (double vs "
                    "numeric/int) and downstream comparisons.")
            elif dialect == "bigquery":
                add("integer_division", "medium",
                    "BigQuery / is floating division like DuckDB, but it "
                    "errors on division by zero where DuckDB returns inf/NaN "
                    "for float operands; DIV() would truncate instead.")
            else:
                add("integer_division", "low",
                    "Snowflake / is floating division like DuckDB; check "
                    "scale/rounding of the result type for integer operands.")

        # NULL ordering: defaults differ per dialect and per direction.
        if isinstance(node, exp.Ordered):
            # sqlglot cannot distinguish explicit NULLS LAST from the
            # default (both nulls_first=False), so check the source.
            explicit = bool(re.search(r"NULLS\s+(FIRST|LAST)",
                                      source_sql, re.I))
            if explicit and dialect == "bigquery":
                add("nulls_ordering", "high",
                    "Explicit NULLS FIRST/LAST: BigQuery transpilation may "
                    "drop or invert the clause (its default is NULLS FIRST "
                    "for ASC, NULLS LAST for DESC); verify the emitted SQL "
                    "keeps the intended null placement.")
            elif explicit:
                add("nulls_ordering", "medium",
                    "Explicit NULLS FIRST/LAST is preserved syntactically, "
                    "but confirm it matches the DuckDB intent: DuckDB and "
                    "Postgres defaults are opposite for ASC "
                    "(DuckDB NULLS FIRST, Postgres NULLS LAST).")
            else:
                add("nulls_ordering", "medium",
                    "ORDER BY without NULLS FIRST/LAST: default null "
                    "placement differs across DuckDB/Postgres/Snowflake/"
                    "BigQuery and flips with ASC/DESC, so tied rows with "
                    "NULL keys can reorder. Pin it explicitly.")

        if isinstance(node, exp.ILike):
            if dialect == "bigquery":
                add("ilike_support", "medium",
                    "BigQuery has no ILIKE; sqlglot rewrites to "
                    "LOWER(x) LIKE LOWER(pattern), which changes collation/"
                    "Unicode case-folding and can defeat indexes/clustering.")
            else:
                add("ilike_support", "low",
                    f"{dialect} supports ILIKE natively; case-folding still "
                    "depends on collation/locale settings.")

        if isinstance(node, exp.DPipe):
            if dialect == "bigquery":
                add("string_concat", "medium",
                    "BigQuery || requires STRING/BYTES operands and errors "
                    "on numbers where DuckDB coerces; NULL propagates in "
                    "both. Cast non-string operands explicitly.")
            elif dialect == "snowflake":
                add("string_concat", "medium",
                    "Snowflake || propagates NULL like DuckDB, but implicit "
                    "casts of non-string operands differ; CONCAT() ignores "
                    "NULLs and is not equivalent.")
            else:
                add("string_concat", "low",
                    "Postgres || propagates NULL like DuckDB; non-text "
                    "operands need an explicit cast where DuckDB coerces.")

        if isinstance(node, exp.Cast):
            target = (node.args.get("to").sql(dialect="duckdb").upper()
                      if node.args.get("to") else "")
            if "DATE" in target or "TIMESTAMP" in target:
                add("date_casting", "medium",
                    "Date/timestamp cast: parsing formats, timezone "
                    "conversion (timestamptz vs naive), and truncation of "
                    "out-of-range values differ by dialect and session "
                    "timezone. Pin the timezone explicitly.")

        if isinstance(node, (exp.DateTrunc, exp.TimestampTrunc)):
            add("date_trunc", "medium",
                "DATE_TRUNC: unit names and timezone handling differ "
                "(BigQuery TIMESTAMP_TRUNC takes the unit unquoted and "
                "truncates in UTC unless a timezone is given); week-start "
                "conventions also differ.")

        if isinstance(node, exp.Limit):
            parent_order = any(
                isinstance(n, exp.Ordered) for n in tree.walk())
            if not parent_order:
                add("limit_without_order_by", "high",
                    "LIMIT without ORDER BY returns an arbitrary subset in "
                    "every dialect; the subset will differ after migration "
                    "even if the SQL is identical.")
            else:
                add("limit", "low",
                    "LIMIT syntax transpiles directly; tie-breaking at the "
                    "limit boundary still depends on ORDER BY uniqueness.")

        if isinstance(node, exp.Boolean):
            add("boolean_literals", "low",
                "TRUE/FALSE literals exist in Postgres/Snowflake/BigQuery, "
                "but DuckDB boolean-to-integer casts and boolean "
                "arithmetic do not port; check any CAST(x AS INTEGER) on "
                "a boolean.")

    return out


def transpile(sql: str, dialect: str) -> TranspileResult:
    """Transpile one DuckDB statement to `dialect` with hazard flags.

    Raises ValueError for an unsupported dialect or unparseable SQL.
    """
    dialect = dialect.lower()
    if dialect not in SUPPORTED_DIALECTS:
        raise ValueError(
            f"unsupported dialect: {dialect!r} "
            f"(supported: {', '.join(SUPPORTED_DIALECTS)})")
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except Exception as exc:
        raise ValueError(f"unparseable DuckDB SQL: {exc}") from exc
    if tree is None:
        raise ValueError("unparseable DuckDB SQL: empty statement")
    return TranspileResult(
        dialect=dialect,
        sql=tree.sql(dialect=dialect),
        hazards=_hazards(tree, dialect, sql),
    )


def transpile_all(sql: str) -> dict[str, dict]:
    """{dialect: TranspileResult.to_dict()} for every supported dialect."""
    return {d: transpile(sql, d).to_dict() for d in SUPPORTED_DIALECTS}
