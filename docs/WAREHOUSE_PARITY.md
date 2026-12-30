# Warehouse parity: does logical work track Postgres?

## Status: MEASURED 30 Dec 2026, one run, small seed

Measured 30 Dec 2026 against a real Postgres 16.2 server
(embedded `pgserver` build, x86_64 Linux, local socket) with
psycopg 3.3.11 and DuckDB logical work measured in the same run
under pinned DuckDB 2.0.1. Full output is recorded below.

- Spearman rho, DuckDB logical work vs Postgres buffer blocks
  (shared+local hit+read): **0.822**
- Spearman rho, DuckDB logical work vs Postgres execution time
  (median of 5 runs): **0.959**
- 20 queries (10 original/rewrite pairs); every rewrite returned
  identical rows to its original on the Postgres seed.
- Rewrite buffer blocks were less than or equal to the original
  in 10/10 pairs (strictly less in 4/10; small tables saturate
  at the same page count). Rewrite median execution time was
  lower in 9/10 pairs; `not_in_to_not_exists_billing` was slower
  on Postgres (0.148 ms vs 0.118 ms) despite 33.3% less DuckDB
  logical work, and stays in the table.

Honest limits: one run, one small seed scale (customers 200 /
orders 5000 and peers), TEMP tables, warm cache, no production
indexes/statistics/concurrency, embedded Postgres not a managed
warehouse. This supports "logical work ranks these queries like
Postgres buffer traffic and time on this workload". It is not a
warehouse cost guarantee, and Snowflake/BigQuery remain
unmeasured. Before this run the script had never been measured;
an earlier version also counted only Shared buffers, which read
zero for TEMP tables (they report Local buffers). The script now
counts Shared + Local.

## The question

SameRows pays Blue miners for reducing deterministic DuckDB
logical work (scan input rows + intermediate rows) while returning
identical rows. That metric is only worth paying for if it ranks
queries roughly the way a real warehouse engine experiences them.
The parity check runs the exact original/rewrite pairs from
`scripts/benchmark.py` (10 tasks, 3 schemas) on Postgres and
correlates DuckDB logical work against:

- buffer blocks touched: root plan node Shared + Local
  Hit/Read Blocks (TEMP tables report Local, permanent tables
  Shared; both counted) from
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

## How to read the result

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

## Recorded run, 30 Dec 2026

PostgreSQL 16.2 on x86_64-pc-linux-gnu (embedded pgserver),
psycopg 3.3.11, `--runs 5`, DuckDB logical work measured in run
(DuckDB 2.0.1). Exit code 0, no row mismatches.

```text
correlated_subquery_decorrelation original: logical_work=26735 buffer_blocks=12802 exec_ms_median=127.018
correlated_subquery_decorrelation rewrite: logical_work=16000 buffer_blocks=34 exec_ms_median=1.811
redundant_self_join_elimination original: logical_work=410210 buffer_blocks=66 exec_ms_median=129.170
redundant_self_join_elimination rewrite: logical_work=20210 buffer_blocks=34 exec_ms_median=2.262
union_all_branch_merge original: logical_work=25430 buffer_blocks=68 exec_ms_median=2.966
union_all_branch_merge rewrite: logical_work=25220 buffer_blocks=34 exec_ms_median=2.947
preaggregation_before_join original: logical_work=10211 buffer_blocks=34 exec_ms_median=1.169
preaggregation_before_join rewrite: logical_work=9549 buffer_blocks=34 exec_ms_median=1.040
having_to_where_pushdown original: logical_work=532 buffer_blocks=2 exec_ms_median=0.055
having_to_where_pushdown rewrite: logical_work=532 buffer_blocks=2 exec_ms_median=0.054
or_equalities_to_in original: logical_work=30210 buffer_blocks=34 exec_ms_median=2.426
or_equalities_to_in rewrite: logical_work=26215 buffer_blocks=34 exec_ms_median=1.849
distinct_removal_with_group_by original: logical_work=630 buffer_blocks=2 exec_ms_median=0.062
distinct_removal_with_group_by rewrite: logical_work=610 buffer_blocks=2 exec_ms_median=0.065
in_to_exists_billing original: logical_work=6979 buffer_blocks=42 exec_ms_median=1.564
in_to_exists_billing rewrite: logical_work=6979 buffer_blocks=42 exec_ms_median=1.560
not_in_to_not_exists_billing original: logical_work=1675 buffer_blocks=3 exec_ms_median=0.118
not_in_to_not_exists_billing rewrite: logical_work=1118 buffer_blocks=3 exec_ms_median=0.148
window_rank_vs_correlated_count original: logical_work=101171 buffer_blocks=352046 exec_ms_median=4339.099
window_rank_vs_correlated_count rewrite: logical_work=40200 buffer_blocks=46 exec_ms_median=9.462
points: 20 queries (10 original/rewrite pairs)
Spearman rho, DuckDB logical work vs Postgres buffer blocks (shared+local hit+read): 0.8218885174472285
Spearman rho, DuckDB logical work vs Postgres execution time: 0.9593527213146685
```

Rerun the command above against your own Postgres and compare;
a different scale, cold cache or real indexes will move these
numbers, and that movement is the honest next measurement.
