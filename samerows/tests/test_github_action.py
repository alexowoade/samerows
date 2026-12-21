"""Layer 7: GitHub Action PR check (pure functions + local CLI)."""
import importlib.util
import json
from pathlib import Path

import pytest

from samerows.receipt import verify_receipt
from samerows.tasks import DDL, ORIGINAL_SQL

_PATH = (Path(__file__).resolve().parents[1]
         / "integrations" / "github_action" / "samerows_pr_check.py")
_spec = importlib.util.spec_from_file_location("samerows_pr_check", _PATH)
pr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pr)

SCHEMA = ";\n".join(DDL) + ";"


def test_file_selection_and_diff_parsing():
    assert pr.select_sql_files(["a.sql", "b.py", "models/c.SQL"]) == \
        ["a.sql", "models/c.SQL"]
    assert pr.parse_git_diff_name_only("x.sql\n\n y.md \n") == \
        ["x.sql", "y.md"]


def test_strip_dbt_jinja():
    sql = ("{{ config(materialized='table') }}\n"
           "SELECT * FROM {{ ref('orders') }} "
           "JOIN {{ source('raw', 'customers') }} ON true")
    out = pr.strip_dbt_jinja(sql)
    assert "config" not in out and "{{" not in out
    assert "orders" in out and "customers" in out


def test_load_schema_accepts_ddl_only():
    ddl, allowed = pr.load_schema(SCHEMA)
    assert allowed == {"customers", "orders"}
    assert len(ddl) == 2
    with pytest.raises(ValueError, match="CREATE TABLE"):
        pr.load_schema(SCHEMA + "\nINSERT INTO customers VALUES (1, 'x');")


def test_histograms_aggregates_only():
    ok = {"orders": {"status": {"distinct_count": 3,
                                 "null_fraction": 0.0,
                                 "buckets": [{"lo": 0, "hi": 10,
                                              "count": 5}]}}}
    assert pr.validate_histograms(ok) == ok
    with pytest.raises(ValueError, match="row-data"):
        pr.validate_histograms({"orders": {"rows": [[1, "paid"]]}})
    with pytest.raises(ValueError, match="row-data"):
        pr.validate_histograms(
            {"orders": {"status": {"buckets": [{"lo": 0, "hi": 1,
                                                "count": 1}],
                                   "samples": ["paid"]}}})
    with pytest.raises(ValueError, match="unknown keys"):
        pr.validate_histograms({"orders": {"status": {"whatever": 1}}})


def test_render_comment_pure():
    result = {
        "file": "models/hero.sql", "error": None, "verified": True,
        "transform_applied": True,
        "transforms": ["correlated_scalar_decorrelation"],
        "work_before": 328, "work_after": 144, "reduction_pct": 56.1,
        "original_sql": "SELECT a FROM t",
        "rewrite_sql": "SELECT a FROM t2",
        "note": "", "receipt_hash": "abc123",
    }
    body = pr.render_comment([result])
    assert "56.1% less" in body
    assert "```diff" in body and "-SELECT a FROM t" in body
    assert "`abc123`" in body
    assert "No changed" in pr.render_comment([])


def test_cli_hero_verified_and_comment_written(tmp_path):
    schema = tmp_path / "schema.sql"
    schema.write_text(SCHEMA)
    model = tmp_path / "hero.sql"
    model.write_text(ORIGINAL_SQL)
    comment = tmp_path / "comment.md"
    out_json = tmp_path / "results.json"
    code = pr.main(["--schema-file", str(schema),
                    "--files", str(model), "README.md",
                    "--comment-file", str(comment),
                    "--output-json", str(out_json),
                    "--fail-on-regression"])
    assert code == 0
    body = comment.read_text()
    assert "Verified rewrite" in body and "% less" in body
    results = json.loads(out_json.read_text())
    assert len(results) == 1
    r = results[0]
    assert r["verified"] and r["work_after"] < r["work_before"]
    assert r["reduction_pct"] > 0
    assert verify_receipt(r["receipt"])


def test_cli_unverifiable_file_exit_codes(tmp_path):
    schema = tmp_path / "schema.sql"
    schema.write_text(SCHEMA)
    model = tmp_path / "missing.sql"
    model.write_text("SELECT * FROM not_in_schema")
    comment = tmp_path / "comment.md"
    base = ["--schema-file", str(schema), "--files", str(model),
            "--comment-file", str(comment)]
    assert pr.main(base) == 0
    assert pr.main(base + ["--fail-on-regression"]) == 1
    assert "Could not verify" in comment.read_text()


def test_cli_bad_histogram_exit_2(tmp_path):
    schema = tmp_path / "schema.sql"
    schema.write_text(SCHEMA)
    hist = tmp_path / "hist.json"
    hist.write_text(json.dumps({"orders": {"rows": [[1]]}}))
    assert pr.main(["--schema-file", str(schema),
                    "--histograms-file", str(hist),
                    "--files"]) == 2


def test_check_pr_named_entry_point(tmp_path):
    schema = tmp_path / "schema.sql"
    schema.write_text(SCHEMA)
    ddl, allowed = pr.load_schema(schema.read_text())
    results, comment = pr.check_pr(["nope.py"], ddl, allowed)
    assert results == []
    assert comment.startswith("## SameRows SQL check")
    assert pr.render_comment is pr.render_pr_comment
