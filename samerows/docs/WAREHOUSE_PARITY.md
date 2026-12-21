# Warehouse parity: does logical work track Postgres?

## Status: NOT YET MEASURED

As of 20 Dec 2026 this has **not been measured**. The build
environment had no Postgres server and no `psycopg` driver, so
`scripts/postgres_parity.py` exits `2` there with an honest
"NOT MEASURED" message. **No correlation number exists yet, and
none is claimed anywhere in this repo.** Any Spearman rho quoted
for SameRows before a real run of the command below would be
fabricated.

## The question

SameRows pays Blue miners for reducing deterministic DuckDB
logical work (scan input rows + intermediate rows) while returning
identical rows. That metric is only worth paying for if it ranks
queries roughly the way a real warehouse engine experiences them.
The parity check runs the exact original/rewrite pairs from
`scripts/benchmark.py` (10 tasks, 3 schemas) on Postgres and
correlates DuckDB logical work against:

- shared blocks touched: root plan node
  `Shared Hit Blocks + Shared Read Blocks` from
  `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)`, and
- execution time: `Execution Time` in ms, median of 3 runs.

Correlation is Spearman rank correlation (implemented in the
script, ties get average ranks, no scipy needed) over all 20
queries (10 originals + 10 rewrites). The script also verifies
each rewrite returns identical rows to its original on the
Postgres seed data; a mismatch is reported and exits `1`.

## Exact command to measure it

You need any reachable Postgres (local install, Docker, or a
throwaway cloud instance) and the psycopg v3 driver. The script
creates TEMP tables only, inside one transaction it rolls back,
so it leaves no permanent tables behind. Point it at a database
you do not mind running `EXPLAIN ANALYZE` in; it sets a 60s
statement timeout.

```bash
pip install "psycopg[binary]"
DATABASE_URL=postgresql://user:pass@localhost:5432/samerows_parity \
    python3 scripts/postgres_parity.py
```

Optional: `--runs N` changes the EXPLAIN repetitions per query
(default 3, median reported).

Exit codes: `0` measured, `2` not measured (psycopg missing or
`DATABASE_URL` unset), `3` not measured (connection/seed/query
failure), `1` measured but a rewrite's rows differed or too few
points. When DuckDB is unavailable in the environment, logical
work falls back to the captured benchmark table in
`docs/PROOF.md` (19 Dec 2026, duckdb 2.0.1) and the output labels
it captured; the Postgres side is always measured in the run.

## Seed data

TEMP tables mirroring the benchmark schemas and scales:
customers 200 / orders 5000, accounts 300 / subscriptions 6000 /
churned 43, products 200 / snapshots 8000, generated with
`generate_series` with the same value patterns as the DuckDB
seeds, then `ANALYZE`d. Same scales means the comparison is
about the metric, not about bigger data; it also means buffer
counts will be small and cache-warm after the first run.

## How to read the result, once it exists

- A high rho (say > 0.8) against shared blocks would support the
  claim "logical work ranks these queries like Postgres buffer
  traffic on this workload". It would not prove warehouse cost
  savings at production scale, with real indexes, statistics,
  concurrency, or columnar storage (Snowflake/BigQuery charge and
  execute differently again).
- A low or negative rho would mean the metric rewards rewrites
  Postgres does not experience as cheaper, and the honest move
  would be to change the metric or narrow the claim, then rerun.
- Execution-time rho will be noisier than buffer rho at this
  scale (sub-millisecond queries, warm cache); treat blocks as
  the primary signal and time as a sanity check.
- Two benchmark pairs have equal logical work before/after
  (`having_to_where_pushdown` 532 -> 532,
  `in_to_exists_billing` 6979 -> 6979); ties are handled by
  average ranks and are part of the honest picture, not removed.

## What to record after a real run

Paste the full script output (per-query lines, both rhos, point
count, DuckDB work source line) into this file with the date,
Postgres version (`SELECT version();`), and where it ran, and
change the status line above. Until then: not measured.
