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
   every honest validator with identical local ledger/standing-best/
   clean-round state derives the same databases and weights.
4. **Red challenge.** Revealed rewrites are public. Reds commit, then
   reveal, counterexample row sets (max 50 rows). The validator builds
   each database from declared DDL plus Red rows, so counterexamples that
   violate keys or checks fail to build and earn zero.
5. **Settle.** Weights are set from final scores. Broken Blues carry
   reward debt into future rounds.

## Baseline earns nothing

The baseline (original query, or standing best surviving rewrite
once one exists) is the free bar. It earns nothing, and neither
does matching it: echo, under-floor saving and standing-best
replay all score exactly zero. Only marginal gain past the
baseline is paid, copies split one capped saving, and unearned
weight burns to UID 0 instead of inflating whoever showed up.

## Scoring math

For a valid, non-duplicate Blue rewrite with logical work `W` against
baseline `B`:

- Provisional reward `R = max(0, (B - W) / B)`, paid only when
  `R >= MIN_SAVING_FLOOR = 0.05`. Echoing the original, failing to beat
  the standing best, or saving under 5% earns exactly zero. Only
  unbroken surviving rewrites lower the standing-best ratchet, which
  `score_round` returns as `new_standing_best_work`.
- If no Red breaks it: Blue score `= R`.
- If a Red breaks it: stake `S = max(R, BREAK_STAKE_FLOOR = 0.05)`,
  Blue score `= -0.5S` as reward debt, first valid Red earns nominal
  bounty `= 0.4S`. The stake floor (live007, 25 Dec 2026) means a
  valid break of a rewrite that earned zero for not beating the
  standing best still slashes at least 0.025 from the holdback bond
  and funds a nominal bounty of at least 0.02; without it that break
  paid Red exactly 0 despite a funded bond. Payable remains capped
  at 0.8 x slash actually collected, so a fresh bondless Blue still
  pays 0 now and the nominal bounty only escrows.
- Self-falsification nets `-0.5S + 0.4S = -0.1S` in raw scores, and
  also loses in actual emission terms (burn-sink weights below),
  before registration costs.
- Duplicate canonical AST hashes earn zero after the earliest commit.
  Duplicate counterexamples earn zero after the earliest commit.
- One coldkey can have only one earning hotkey per round, enforced
  inside `score_round` from metagraph-supplied coldkeys (never
  self-reported), so Sybil farms cannot multiply earnings.
- Weights are capped proportional to score, never normalized up to 1:
  weight `= score / max(1, total positive)`, and the unallocated
  remainder routes to the burn UID 0 on both mechanisms. A lone small
  Red bounty keeps only its bounty share of mechid 1 instead of
  capturing the whole Red pool; an empty round is `{0: 1.0}`, never
  an empty weight row. Negative scores cannot be expressed as on-chain
  weights, so they are carried as reward debt keyed by coldkey
  (hotkey rotation under the same coldkey does not whitewash it),
  persisted to a JSON ledger file with an append-only audit log.

## Equivalence, stated honestly

SameRows does not claim formal proof of equivalence for general SQL.
Equivalence is established by typed comparison (float cells 1e-9
relative tolerance for AVG rounding, all else exact) on hidden adversarial
databases (NULLs, duplicates, empty tables, boundary values, skew), and
then defended by a paid Red market whose entire income comes from finding
the case the validator missed. A rewrite that survives earns because
breaking it was profitable and nobody could.

## Determinism

Pinned DuckDB and sqlglot versions, `threads=1`, external access disabled,
logical work counted as max(operator intermediate rows, scan input
rows_scanned) per operator, never wall-clock time, so a full-table
scan filtering to one row is charged for the scan.
Every candidate runs in a disposable worker with a hard timeout and row
cap. Same input, same score, on every validator.

## Anti-gaming summary

| Attack | Defence |
|---|---|
| Echo original query | Beats-baseline floor, earns zero |
| Cosmetic clone farm | Canonical AST dedup, earliest commit only |
| Copy after reveal | Commit-reveal for Blue and Red |
| Self-falsification | Slash 0.5R exceeds bounty 0.4R; burn-sink capped weights keep a lone break from capturing the Red pool |
| Impossible counterexample | Rows loaded structurally under declared DDL via parameterized inserts; table allowlist, column counts, finite values, constraint violations fail |
| Schema-swap on empty results | Exact column name + SQL type equality alongside typed rows |
| Commit-griefing | Commit-reveal state machine; hash-mismatch reveals rejected, non-reveal debt penalty |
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

mechid 0 pays Blue optimizers, mechid 1 pays Red falsifiers. The
on-chain split is currently equal 50/50 (set live 19 Dec 2026,
extrinsic 8697044-0006). With burn-sink capped weights, a lone break
with bounty 0.4R captures only that fraction of the Red pool.
Slash debt alone does not fund that bounty: debt against an
abandonable fresh Blue coldkey is uncollected, so a two-coldkey
attacker (fresh Blue, second Red) would otherwise collect 0.4R per
round while the slash is never paid. Bounty payable is therefore
capped at 0.8 x slash actually collected from the target coldkey's
holdback bond (half of adjusted Blue earnings withheld, cap 0.5,
seized first on a break); any remainder is escrowed and released
only as the target repays slash debt from later earnings. Repayment
funding is reserved on the escrow entry itself (funded_amount,
oldest first) even when the earning Red coldkey owns no known UID
that round, and auto-releases at that coldkey's current UID when it
owns one again, so a target that fully repays while the earner is
absent does not strand the bounty; it is never paid to a reassigned
UID's new owner. Fresh
Blue self-farming collects zero at 50/50 or 80/20, whoever owns the
keys. Cost: breaking a bondless fresh Blue pays Red nothing now. Recommended
owner action, pending Alex running it on his terminal: move the split
to 80% Blue / 20% Red so Red bounties are bounded further below Blue
slashes in emitted alpha. Not yet changed on chain; this document does
not claim it.

## Crowded-Blue scaling and disposable-coldkey burn-in

Red bounty is scaled by 1/max(1, S_B), where S_B is total Blue
provisional score that round. When many Blues earn, S_B > 1 grows the
Blue weight denominator; scaling the bounty by the same denominator
keeps self-falsification negative at every S_B, including the current
50/50 split (tested at S_B = 1.5, 3 and 10).

A newly registered coldkey's provisional reward is capped by a burn-in
ramp: multiplier 0.1 in its first epoch, rising to 1.0 over 10 epochs
and 5 clean rounds (validator-supplied age/history, never
self-reported). First-epoch maximum Red bounty against it is
0.4 x 0.1 = 0.04 of Red pool weight, below the observed testnet
registration burn of 0.43-0.54 test TAO in pool-share terms, so a
disposable Blue cannot farm its own bounty to cover registration.
Epoch emission value versus burn cost must still be calibrated by the
validator before mainnet; that calibration is a governed parameter,
not an assumption baked into the mechanism.

The recommended 80/20 split remains a pending owner action. Split
changes are rate-limited to once per 7,200 blocks; the window from
the mechanism-count change clears around block 8704244. No chain
change has been made; live split stays 50/50 until Alex runs it.

## Audit hardening (27 Dec 2026)

- Holdback bond release: a clean earning Blue receives back 25% of
  its pre-round bond per round as payable credit. A never-returned
  bond is dead money and self-attack recovers 80% of dead value;
  with release the bond has opportunity value the attacker forfeits.
- Winner-take-all Blue payout: one task has one saving to pay
  for, and only the best unbroken rewrite (lowest logical work,
  earliest commit on a tie) earns it. The earlier 2%
  near-equal-work band had a cliff (peer audit, 30 Dec 2026): a
  copy padded with one extra small scan to 2.31% extra work
  escaped the band and earned in full under a second coldkey, and
  three padded copies filled the Blue pool. Proportional
  common-saving sharing then capped the total but left
  crowding-out: N padded copies diluted the honest best rewrite's
  share toward zero without beating it. Winner-take-all removes
  dilution at every padding level: a copy earns only by actually
  beating the best work. Tradeoff, stated plainly: the second
  honest rewrite earns 0 that round. The winner is picked by
  logical work, not provisional, so an aged copy cannot outrank a
  fresh honest best rewrite through burn-in alone. Canonical-hash
  dedup alone did not stop distinct-hash variants.
- Timeout evasion: recursive CTEs are rejected; a candidate timing
  out on a counterexample is retried at 4x budget and still timing
  out is a break. Worker/infrastructure failure is not a break.
- Decoy absorption: Red target order is shuffled per Red per round
  (one commit per Red remains; per-target commits are future work).
- Seed freshness: live rounds require --discover, refuse supplied
  block hashes, and wait for a seed block at least
  --seed-block-delay (default 2) blocks after Blue commits close.
- Summed money columns are DECIMAL, not DOUBLE: float addition is
  not associative and exact comparison could slash an honest
  pre-aggregation rewrite for rounding alone.
