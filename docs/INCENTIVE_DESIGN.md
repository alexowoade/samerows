# SameRows Incentive Design

## The commodity

Verified SQL rewrites that return exactly the same rows for less logical
work, plus counterexample databases that prove a rewrite wrong. Buyers are
data teams whose ORM and AI-generated SQL burns warehouse credits. The
product surface is a GitHub PR check and a query-optimization API: only
schema DDL, statistics and SQL leave the customer boundary, never row data.

## Round phases

1. **Task publish.** Validator publishes original SQL, schema DDL with
   keys/checks, allowed tables, and the baseline work (original query or
   standing best rewrite, whichever is lower).
2. **Blue commit.** Miners commit `hash(uid, salt, rewrite)`. Nothing is
   visible to copy.
3. **Blue reveal.** Rewrites are revealed and validated against hidden
   databases generated from a seed derived after the commit deadline, so
   every honest validator derives the same databases and the same weights.
4. **Red challenge.** Revealed rewrites are public. Reds commit, then
   reveal, counterexample row sets (max 50 rows). The validator builds
   each database from declared DDL plus Red rows, so counterexamples that
   violate keys or checks fail to build and earn zero.
5. **Settle.** Weights are set from final scores. Broken Blues carry
   reward debt into future rounds.

## Scoring math

For a valid, non-duplicate Blue rewrite with logical work `W` against
baseline `B`:

- Provisional reward `R = max(0, (B - W) / B)`. Echoing the original or
  failing to beat the standing best earns exactly zero.
- If no Red breaks it: Blue score `= R`.
- If a Red breaks it: Blue score `= -0.5R` as reward debt, first valid
  Red earns bounty `= 0.4R`.
- Self-falsification nets `-0.5R + 0.4R = -0.1R`, before registration
  costs. Attacking your own rewrite loses money by construction.
- Duplicate canonical AST hashes earn zero after the earliest commit.
  Duplicate counterexamples earn zero after the earliest commit.
- One coldkey can have only one earning hotkey per round, so Sybil farms
  cannot multiply earnings with distinct payloads.
- Positive scores normalize to weights summing to 1. Negative scores
  cannot be expressed as on-chain weights, so they are carried as reward
  debt that offsets future earnings before any weight is set.

## Equivalence, stated honestly

SameRows does not claim formal proof of equivalence for general SQL.
Equivalence is established by exact typed comparison on hidden adversarial
databases (NULLs, duplicates, empty tables, boundary values, skew), and
then defended by a paid Red market whose entire income comes from finding
the case the validator missed. A rewrite that survives earns because
breaking it was profitable and nobody could.

## Determinism

Pinned DuckDB and sqlglot versions, `threads=1`, external access disabled,
logical work counted as operator intermediate rows, never wall-clock time.
Every candidate runs in a disposable worker with a hard timeout and row
cap. Same input, same score, on every validator.

## Anti-gaming summary

| Attack | Defence |
|---|---|
| Echo original query | Beats-baseline floor, earns zero |
| Cosmetic clone farm | Canonical AST dedup, earliest commit only |
| Copy after reveal | Commit-reveal for Blue and Red |
| Self-falsification | Slash 0.5R exceeds bounty 0.4R, net negative |
| Impossible counterexample | Built from declared DDL, constraint violations fail |
| Validator DoS | Allowlist SQL, timeout worker, row and size caps |
| Sybil hotkeys | One earning hotkey per coldkey per round |
| Weight copying | Commit-reveal weights, deterministic receipts |
| Stale replay | Standing-best baseline ratchet, replay earns zero |

## Limits

- DuckDB logical work is a proxy for warehouse cost, not a billing meter.
  Dialect transfer to Snowflake/BigQuery needs per-dialect validation
  before a rewrite is sold as production-ready.
- Equivalence is adversarially tested, not formally proven.
- Red bounties only work if challenge windows are long enough for Reds
  to search. Window length is a governed parameter, tuned on testnet.

## Native dual mechanisms

mechid 0 pays Blue optimizers, mechid 1 pays Red falsifiers, equal
50/50 emission split set live on testnet. Slash stays as reward debt
inside the Blue mechanism; bounty is paid from the Red mechanism.
With equal splits, self-falsification still nets negative: the Blue
side loses 0.5R of future Blue earnings while the Red side gains
0.4R of Red earnings, and both mechanisms draw on equal emission.
