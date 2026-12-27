# SameRows GTM and mainnet economics

Status: planning document. SameRows is live on Bittensor **testnet**
(NetUID 746, registered 19 Dec 2026, block 8696671; dual mechanism,
mechid 0 Blue / mechid 1 Red, live split 50/50). There is **no
mainnet subnet, no deployed escrow contract, and no paying customer**
today. Every price and revenue number below is illustrative and
labelled with its assumptions; none is a forecast.

## ICP: who pays, and why

Mid-market data teams (roughly 20-500 employees) running dbt on
Snowflake, BigQuery or Postgres, where:

- warehouse spend is a visible line item someone owns (data lead /
  analytics engineering lead), but nobody has time to hand-optimize
  the long tail of models;
- models change through pull requests, so a PR check fits the existing
  review habit instead of demanding a new dashboard;
- security review blocks tools that need warehouse credentials or row
  access, which is exactly the objection SameRows is built to not
  raise.

Not the ICP: tiny teams whose warehouse bill is noise, and enterprises
with a dedicated performance team and procurement cycles longer than
the savings. The wedge is the GitHub PR check
(`integrations/github_action/`), then the gateway API
(`gateway/`) for teams that want optimization as a service call, then
paid subnet jobs for queries the local rule engine cannot crack.

## No-row-data posture (the sales argument and the constraint)

Zero-PII here means no table rows ingested; SQL literals and
histogram string min/max can still contain personal data if a
customer supplies them, so inputs must be reviewed.

- Inputs are SQL text, schema DDL, and optional aggregate column
  histograms. The PR check rejects `INSERT`s in the schema file and
  row-shaped keys in histograms; there is no warehouse connection to
  misconfigure.
- Verification runs on edge-case databases synthesized from the DDL.
  The customer never ships rows, and SameRows never holds credentials.
- The honest cost of that posture: synthesized data cannot prove a
  rewrite is cheaper on the customer's real distribution, only that
  it returns the same rows on adversarial edge cases and does less
  logical work there. Savings claims must stay in those terms until a
  customer measures their own warehouse bill before/after.

## Pricing tiers (illustrative)

Assumption: pricing anchored to a fraction of measured warehouse
savings is attractive but unverifiable by us under no-row-data, so tiers
are flat per seat/repo with a job allowance. Illustrative only:

| Tier | Price (illustrative) | Includes |
| --- | --- | --- |
| PR check | Free, open source | Local rewrite + verification in CI, receipt hash |
| Team | $49/repo/month | Hosted gateway, 500 optimize jobs/month, dialect hazard reports |
| Growth | $249/repo/month | 5,000 jobs/month, paid subnet jobs for hard queries, priority transforms |
| Enterprise | Custom | Self-hosted gateway, custom allowlists, support |

Unit sanity check, with explicit assumptions: if a mid-market
Snowflake bill is $5,000/month (assumption) and verified rewrites cut
scan work on checked models by 10% (assumption, not measured), that is
$500/month of value against a $49-249 fee. If either assumption is
wrong by 5x, the Growth tier does not clear; that is why the free PR
check, which lets a team measure reductions on its own models first,
is the wedge.

## Gamma credits / buyback unit economics

Design intent (not live): paid gateway/subnet jobs settle through
`contracts/SameRowsEscrow.sol`, splitting each fee by basis points
between the optimizer (payee), a buyback address and treasury. The
buyback leg converts customer revenue into demand for the subnet's
alpha/Gamma credits, so miner rewards are partly funded by real fees
rather than emissions alone.

Illustrative arithmetic, every input an assumption:

- Fee per paid job: $2.00 (assumption; a hard query, not every PR).
- Split: 70% payee / 20% buyback / 10% treasury (assumption;
  contract-enforced bps, owner-adjustable).
- Volume: 1,000 paid jobs/month (assumption, roughly 4 Growth-tier
  customers using half their allowance on hard queries).

Then: $2,000/month gross fees, $1,400 to optimizers, $400/month of
buyback, $200 treasury. At 10,000 jobs/month the buyback leg is
$4,000/month. Whether that moves alpha price depends on float and
emission value at the time, which this document does not estimate:
buyback is a demand floor and an alignment signal, not a price
promise. The failure mode to avoid is promising yield from buyback;
the honest claim is only that fees route on-chain where anyone can
audit the split.

## Mainnet migration economics (honest version)

What testnet proved: subnet creation, activation, dual-mechanism
configuration, separate miner coldkeys, validator weight rows
(NetUID 746; see `docs/TESTNET_RUNBOOK.md` and `docs/PROOF.md`). What
it did not prove: anything about mainnet cost or demand.

- Mainnet subnet registration requires locking TAO at a dynamic,
  market-set cost that can be large and moves with demand for subnet
  slots. No number is quoted here because any figure would be stale
  on arrival; the decision needs the live lock cost on the day, plus
  Alex's explicit word and funds. Testnet registration cost
  (1.0 test TAO price, 0.001731779 fee) says nothing about mainnet.
- The lock is opportunity cost, not spend: locked TAO is exposed to
  price movement and to the subnet's own alpha dynamics, and
  deregistration/immunity rules can put it at risk if the subnet
  underperforms. Treat it as capital at risk, sized accordingly.
- Ongoing mainnet costs: validator/miner infrastructure, EVM escrow
  deployment and audit on Subtensor EVM (testnet chain 945 first),
  and the operational cost of continuous rounds. None is budgeted
  here; each needs its own explicit approval.
- Revenue must clear those costs from fees (above) plus emissions
  whose value is not estimated here. Until paid demand is proven off
  testnet, mainnet migration is a capital decision, not a growth
  milestone, and this document makes **no mainnet claim**.

Sequencing: prove paid demand with the PR check and gateway first,
deploy escrow on chain 945 testnet, verify the IGamma/IMetagraph
precompile interfaces against the live chain, and only then price the
mainnet lock with real numbers.

## Risks

- **Equivalence is tested, not proven.** Adversarial synthesized
  databases plus Red counterexamples shrink the risk; they do not
  eliminate it. A wrong rewrite in production is the worst outcome,
  so receipts, conservative transforms and human PR review stay in
  the loop.
- **Dialect gap.** Verification is DuckDB; Snowflake/BigQuery/Postgres
  semantics differ (`samerows/dialects.py` flags the known hazards).
  A rewrite verified in DuckDB still needs dialect-side checking.
- **Logical work is a proxy.** Intermediate rows on synthesized data
  correlate with warehouse scan cost; they are not the customer's
  bill. Pricing must survive that gap being wide.
- **Incumbents.** Warehouse-native optimizers and dbt tooling vendors
  can copy a PR check; the defensible asset is the adversarial
  Blue/Red verification market, which is also the hardest part to run.
- **Chain risk.** Dynamic lock cost, emission rule changes, precompile
  interface drift, and alpha illiquidity can each break the economics
  above. The escrow's interface assumptions are labelled verify-
  before-deploy for exactly this reason.
- **Concentration.** Early revenue from a handful of repos is fragile;
  the free tier must convert on measured savings, not on token
  incentives.
