"""Layer 7: DuckDB -> postgres/snowflake/bigquery transpilation hazards."""
import pytest

from samerows.dialects import transpile, transpile_all

KITCHEN_SINK = (
    "SELECT a || b AS label, 7 / 2 AS ratio, CAST(ts AS DATE) AS d, "
    "DATE_TRUNC('month', ts) AS m, TRUE AS flag FROM t "
    "WHERE name ILIKE 'x%' ORDER BY a NULLS FIRST LIMIT 10"
)


def _codes(result):
    return {h.code: h.severity for h in result.hazards}


def test_all_dialects_transpile_with_hazards():
    out = transpile_all(KITCHEN_SINK)
    assert set(out) == {"postgres", "snowflake", "bigquery"}
    for dialect, result in out.items():
        assert result["dialect"] == dialect
        assert result["sql"]
        codes = {h["code"] for h in result["hazards"]}
        assert {"integer_division", "nulls_ordering", "ilike_support",
                "string_concat", "date_casting", "date_trunc",
                "boolean_literals"} <= codes


def test_postgres_integer_division_high_and_cast():
    result = transpile("SELECT 7 / 2 FROM t", "postgres")
    assert _codes(result)["integer_division"] == "high"
    assert "CAST" in result.sql.upper()


def test_bigquery_ilike_rewritten_and_nulls_high():
    result = transpile(KITCHEN_SINK, "bigquery")
    assert "ILIKE" not in result.sql.upper()
    assert "LOWER" in result.sql.upper()
    assert _codes(result)["nulls_ordering"] == "high"
    assert _codes(result)["ilike_support"] == "medium"


def test_limit_without_order_by_high():
    for dialect in ("postgres", "snowflake", "bigquery"):
        result = transpile("SELECT a FROM t LIMIT 5", dialect)
        assert _codes(result)["limit_without_order_by"] == "high"


def test_order_by_without_nulls_spec_flagged():
    result = transpile("SELECT a FROM t ORDER BY a", "snowflake")
    assert _codes(result)["nulls_ordering"] == "medium"


def test_plain_query_no_hazards():
    result = transpile("SELECT a, SUM(b) FROM t GROUP BY a", "postgres")
    assert result.hazards == []
    assert result.to_dict()["sql"] == result.sql


def test_unsupported_dialect_and_bad_sql():
    with pytest.raises(ValueError, match="unsupported dialect"):
        transpile("SELECT 1", "mysql")
    with pytest.raises(ValueError, match="unparseable"):
        transpile("", "postgres")
