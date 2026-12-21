# SameRows GitHub Action (PR check)

Zero-PII SQL optimization check for pull requests. It suggests a
cheaper rewrite of changed `.sql` / dbt model files only when the
rewrite returns identical results on edge-case databases synthesized
from your schema DDL, and reports the logical-work reduction with a
verification receipt hash.

## What it reads, and what it never reads

Reads only:

- changed `.sql` files in the PR (dbt `ref()` / `source()` / `config()`
  Jinja is stripped best-effort),
- a schema file of `CREATE TABLE` statements (an `INSERT` in that file
  is rejected: rows never enter this tool),
- optionally, aggregate column histograms JSON: distinct counts, null
  fractions, min/max, bucket counts. Any row-shaped key (`rows`,
  `records`, `data`, `samples`, `values`, ...) anywhere in the file is
  rejected, and unknown keys are rejected so row data cannot hide
  under a new name.

It never connects to a warehouse, never reads production rows, and
makes no network calls beyond `pip install` of its pinned deps.
Histograms weight the synthesized databases: distinct counts cap
each column's value pool, null fractions set NULL rates on nullable
columns, min/max and bucket counts (sampled by count) bound the
generated values, and row counts scale table sizes (capped at 800
rows per table so the check stays cheap). The reported logical
work is measured on those histogram-weighted databases and the
rewrite's equivalence is re-checked there, on top of the DDL-only
edge-case databases. Aggregates shape synthetic rows; they are
never treated as, or mixed with, production rows.

## Usage

```yaml
name: SameRows
on: pull_request
jobs:
  samerows:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0   # needed for the base...HEAD diff
      - uses: alexowoade/samerows/integrations/github_action@main
        with:
          schema-file: dbt/schema.sql
          # histograms-file: dbt/histograms.json   # optional
          fail-on-regression: "true"
```

Inputs: `schema-file` (required), `histograms-file` (optional),
`fail-on-regression` (`"true"`/`"false"`, default `"false"`),
`base-ref` (optional; defaults to the PR base SHA).

Histogram shape: `{"orders": {"status": {"distinct_count": 3,
"null_fraction": 0.0}, "amount": {"min": 0, "max": 500,
"row_count": 100000, "buckets": [{"lo": 0, "hi": 100,
"count": 900}, {"lo": 100, "hi": 500, "count": 100}]}}}`.

The action writes `samerows-pr-comment.md` (the PR comment body: diff,
percent logical-work reduction, receipt hash) and
`samerows-pr-results.json`, and uploads both as an artifact. Posting
the comment is deliberately left to your workflow (for example with
`gh pr comment --body-file samerows-pr-comment.md`), so the action
needs no write token of its own.

Exit codes: `0` ok, `1` regression or unverifiable file when
`fail-on-regression` is true, `2` bad inputs (schema/histogram/file
errors). A file whose tables are missing from the schema file counts
as unverifiable, not as a pass.

## Run it locally (no GitHub needed)

```bash
python integrations/github_action/samerows_pr_check.py \
  --schema-file schema.sql \
  --files models/orders.sql models/customers.sql \
  --fail-on-regression
# or against a git range:
python integrations/github_action/samerows_pr_check.py \
  --schema-file schema.sql --base origin/main
```

## Honest limits

Logical work is DuckDB logical work (max of intermediate rows and rows_scanned scan input) on synthesized edge-case
databases: a proxy for warehouse scan work, not a billing measurement.
Equivalence is adversarially tested on synthesized data, not formally
proven. Rewrites are DuckDB SQL; see `samerows/dialects.py` for
Postgres/Snowflake/BigQuery transpilation hazards before applying one
to a warehouse model.
