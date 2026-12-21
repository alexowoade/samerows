#!/usr/bin/env python3
"""SameRows PR check: zero-PII SQL optimization check for pull requests.

Reads ONLY:
  - the changed .sql / dbt model files in the PR,
  - a schema DDL file (CREATE TABLE statements only; INSERTs are
    rejected, because rows never enter this tool),
  - an optional column-histograms JSON of aggregates (distinct counts,
    null fractions, min/max, bucket counts). Any row-shaped key
    (rows/records/data/samples/values/...) anywhere in that file is
    rejected outright.

For each SQL file it runs the local Blue rewrite search and verifies
equivalence on edge-case databases synthesized from the DDL alone
(neurons.miner.blue_search -> samerows sandbox). When histograms
are supplied they also weight a second set of synthesized databases
(samerows.generator: distinct/null/min-max/bucket/row-count
aggregates shape the generated rows) and the reported logical work
is measured on those, with equivalence re-checked there. No
database connection, no production data, no network call.

Exit codes: 0 = ok (or regressions found but --fail-on-regression not
set), 1 = regression/unverified file with --fail-on-regression,
2 = bad inputs (schema/histogram/file errors).
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

# Make the SameRows packages importable when run from a checkout of
# this repo (integrations/github_action/ -> repo root is parents[2]).
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from samerows.zero_pii import (  # noqa: E402
    HISTOGRAM_BUCKET_KEYS, HISTOGRAM_COLUMN_KEYS, ROW_DATA_KEYS,
    parse_schema_ddl)
from samerows.zero_pii import validate_histograms as _validate_histograms  # noqa: E402


# --- pure helpers -------------------------------------------------------

def is_sql_file(path: str) -> bool:
    return path.lower().endswith(".sql")


def select_sql_files(paths) -> list[str]:
    return [p for p in paths if is_sql_file(p)]


def parse_git_diff_name_only(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def changed_files_from_git(base: str, head: str = "HEAD",
                           cwd: str | None = None) -> list[str]:
    proc = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...{head}"],
        capture_output=True, text=True, cwd=cwd, check=True)
    return parse_git_diff_name_only(proc.stdout)


def strip_dbt_jinja(sql: str) -> str:
    """Best-effort dbt -> plain SQL: drop config() and comments,
    ref('x') -> x, source('a','b') -> b. Anything else Jinja-shaped is
    removed; if that breaks the SQL, verification reports it honestly
    instead of guessing."""
    sql = re.sub(r"\{#.*?#\}", " ", sql, flags=re.S)
    sql = re.sub(r"\{\{-?\s*config\(.*?\)\s*-?\}\}", " ", sql, flags=re.S)
    sql = re.sub(
        r"\{\{-?\s*source\(\s*'[^']+'\s*,\s*'([^']+)'\s*\)\s*-?\}\}",
        r"\1", sql)
    sql = re.sub(r"\{\{-?\s*ref\(\s*'([^']+)'\s*\)\s*-?\}\}", r"\1", sql)
    sql = re.sub(r"\{%.*?%\}", " ", sql, flags=re.S)
    sql = re.sub(r"\{\{.*?\}\}", " ", sql, flags=re.S)
    return sql.strip().rstrip(";").strip()


def load_schema(text: str) -> tuple[list[str], set[str]]:
    """DDL statements + allowed tables from a schema file.

    Only CREATE TABLE is accepted (samerows.zero_pii). An INSERT means
    row data is trying to enter a zero-PII tool: reject the file.
    """
    ddl, allowed = parse_schema_ddl(text)
    if not ddl:
        raise ValueError("schema file contains no CREATE TABLE statements")
    return ddl, allowed


def validate_histograms(obj) -> dict:
    """Aggregate-only histograms; row-shaped keys rejected anywhere."""
    return _validate_histograms(obj)


def _histogram_weighted(cleaned: str, rewrite_sql: str,
                        ddl: list[str], allowed: set[str],
                        histograms) -> dict | None:
    """Logical work + equivalence on histogram-weighted databases.

    Returns None when the weighted databases cannot run the original
    query (caller keeps the edge-database numbers and says so);
    a rewrite mismatch there is reported, not hidden."""
    from samerows.generator import generate_databases
    from samerows.sandbox import evaluate_rewrite, original_work

    databases = generate_databases(42, count=3, ddl=ddl,
                                   histograms=histograms)
    try:
        work_before = original_work(cleaned, databases)
    except ValueError:
        return None
    ev = evaluate_rewrite(cleaned, rewrite_sql, databases, allowed)
    try:
        work_after = original_work(rewrite_sql, databases)
    except ValueError:
        work_after = None
    return {"work_before": work_before, "work_after": work_after,
            "equivalent": ev.valid, "reason": ev.reason,
            "databases": len(databases)}


def check_sql(sql: str, ddl: list[str], allowed: set[str],
              histograms=None) -> dict:
    """Rewrite + verify one query. Returns a JSON-able result dict.

    With histograms, reported work is measured on histogram-weighted
    synthesized databases and equivalence must hold there too."""
    from neurons.miner import BlueTask, blue_search
    from samerows.dialects import transpile_all
    from samerows.receipt import make_receipt
    from samerows.red_engine import find_counterexample

    cleaned = strip_dbt_jinja(sql)
    result = blue_search(BlueTask(original_sql=cleaned, ddl=ddl,
                                  allowed_tables=sorted(allowed)))
    work_before = result.get("baseline_work")
    red_break = None
    if result.get("transform_applied"):
        red_break = find_counterexample(
            cleaned, result["rewrite_sql"], ddl, sorted(allowed))
    survived_red = red_break is None
    verified = bool(result.get("transform_applied")
                    and result.get("logical_work") is not None
                    and survived_red)
    work_after = result.get("logical_work", work_before)
    note = result.get("note", "")
    histograms_weighted = False
    if histograms is not None and work_before is not None:
        weighted = _histogram_weighted(
            cleaned, result["rewrite_sql"], ddl, allowed, histograms)
        if weighted is None:
            note = (note + " Histograms supplied but the weighted "
                    "databases could not run the original query; "
                    "work reported on edge-case databases.").strip()
        else:
            histograms_weighted = True
            work_before = weighted["work_before"]
            work_after = weighted["work_after"] \
                if result.get("transform_applied") else work_before
            if result.get("transform_applied") \
                    and not weighted["equivalent"]:
                verified = False
                note = (note + " Rewrite failed equivalence on "
                        "histogram-weighted databases: "
                        f"{weighted['reason']}.").strip()
    reduction_pct = None
    if work_before and work_after is not None:
        reduction_pct = round(100.0 * (work_before - work_after)
                              / work_before, 2)
    receipt = make_receipt(cleaned, result["rewrite_sql"],
                           result.get("transforms", []),
                           work_before, work_after, verified)
    regression = bool(
        work_before is not None and work_after is not None
        and work_after > work_before)
    return {
        "original_sql": cleaned,
        "rewrite_sql": result["rewrite_sql"],
        "transform_applied": bool(result.get("transform_applied")),
        "transforms": result.get("transforms", []),
        "verified": verified,
        "survived_red_challenge": survived_red,
        "red_counterexample": red_break,
        "dialect_hazards": transpile_all(result["rewrite_sql"]),
        "work_before": work_before,
        "work_after": work_after,
        "reduction_pct": reduction_pct,
        "regression": regression,
        "histograms_weighted": histograms_weighted,
        "note": note,
        "receipt": receipt,
        "receipt_hash": receipt["receipt_hash"],
    }


def render_pr_comment(results: list[dict],
                   histograms_used: bool = False) -> str:
    """PR comment markdown body. Pure function of the results."""
    lines = ["## SameRows SQL check", ""]
    lines.append(
        "Zero-PII: verified locally against edge-case databases "
        "synthesized from schema DDL"
        + ("; logical work measured on databases weighted by the "
           "supplied aggregate column histograms (distinct counts, "
           "null fractions, min/max, buckets, row counts shape the "
           "synthesized rows)" if histograms_used else "")
        + ". No production rows were read.")
    lines.append("")
    if not results:
        lines.append("No changed `.sql` files to check.")
        return "\n".join(lines) + "\n"
    for r in results:
        lines.append(f"### `{r['file']}`")
        lines.append("")
        if r.get("error"):
            lines.append(f"Could not check: {r['error']}")
            lines.append("")
            continue
        if r["verified"] and r["reduction_pct"] is not None:
            lines.append(
                f"Verified rewrite, logical work "
                f"{r['work_before']} -> {r['work_after']} "
                f"(**{r['reduction_pct']}% less**) via "
                f"{', '.join(r['transforms'])}.")
        elif r["work_before"] is not None:
            lines.append(
                "No verified cheaper rewrite found; original kept "
                f"(logical work {r['work_before']}). {r['note']}")
        else:
            lines.append(
                "Could not verify against the supplied schema "
                f"(tables missing or query not runnable on synthesized "
                f"data). {r['note']}")
        lines.append("")
        if r["transform_applied"]:
            diff = difflib.unified_diff(
                r["original_sql"].splitlines(),
                r["rewrite_sql"].splitlines(),
                fromfile="original", tofile="rewrite", lineterm="")
            lines.append("```diff")
            lines.extend(diff)
            lines.append("```")
            lines.append("")
        lines.append(f"Verification receipt: `{r['receipt_hash']}`")
        lines.append("")
    lines.append(
        "_Logical work is DuckDB logical work (max of intermediate rows and rows_scanned scan input) on synthesized "
        "edge-case databases, a proxy for warehouse scan work, not a "
        "billing measurement. Equivalence is adversarially tested, "
        "not formally proven._")
    return "\n".join(lines) + "\n"


# Backwards-compatible alias.
render_comment = render_pr_comment


def check_pr(files: list[str], ddl: list[str], allowed: set[str],
             histograms: dict | None = None) -> tuple[list[dict], str]:
    """Check changed SQL files and generate the PR comment markdown.

    Returns (results, comment_markdown). Pure apart from reading the
    named files and running the local verification sandbox; no GitHub
    API, no network, no warehouse.
    """
    results = []
    for path in select_sql_files(files):
        try:
            result = check_sql(Path(path).read_text(), ddl, allowed,
                               histograms=histograms)
        except OSError as exc:
            result = {"error": str(exc), "regression": False,
                      "verified": False, "work_before": None}
        result["file"] = path
        results.append(result)
    comment = render_pr_comment(
        results,
        histograms_used=any(r.get("histograms_weighted")
                            for r in results))
    return results, comment


# --- CLI ------------------------------------------------------------------

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema-file", required=True,
                        help="CREATE TABLE DDL only, no rows")
    parser.add_argument("--histograms-file",
                        help="optional aggregate column histograms JSON")
    parser.add_argument("--files", nargs="*", default=None,
                        help="explicit file list (overrides git diff)")
    parser.add_argument("--base", help="git base ref for diff")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--fail-on-regression", action="store_true",
                        help="exit 1 if a rewrite regresses or a file "
                             "cannot be verified")
    parser.add_argument("--comment-file",
                        default="samerows-pr-comment.md")
    parser.add_argument("--output-json",
                        help="also write machine-readable results here")
    args = parser.parse_args(argv)

    try:
        ddl, allowed = load_schema(Path(args.schema_file).read_text())
        histograms = None
        if args.histograms_file:
            histograms = validate_histograms(
                json.loads(Path(args.histograms_file).read_text()))
        if args.files is not None:
            files = select_sql_files(args.files)
        elif args.base:
            files = select_sql_files(
                changed_files_from_git(args.base, args.head))
        else:
            files = []
    except (OSError, ValueError, json.JSONDecodeError,
            subprocess.CalledProcessError) as exc:
        print(f"samerows_pr_check: bad inputs: {exc}", file=sys.stderr)
        return 2

    results, comment = check_pr(files, ddl, allowed, histograms)
    Path(args.comment_file).write_text(comment)
    print(comment)
    if args.output_json:
        Path(args.output_json).write_text(json.dumps(results, indent=2))
    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a") as fh:
            fh.write(f"comment-file={args.comment_file}\n")
            fh.write(f"files-checked={len(results)}\n")

    bad = [r for r in results
           if r.get("regression") or r.get("error")
           or r.get("work_before") is None]
    if bad and args.fail_on_regression:
        print(f"samerows_pr_check: {len(bad)} file(s) regressed or "
              "could not be verified", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
