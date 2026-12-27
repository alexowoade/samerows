# SameRows go-to-market, one page

I have no customers today. This page is my plan, not traction.

## Who it is for

Backend and data teams who own slow reporting SQL and fear changing it.
The buyer is the person who pays the warehouse bill or gets paged when a
dashboard number changes. The user is the engineer opening a pull request
with a query rewrite.

## Pain

A rewrite can look faster and still drop rows for customers with no
orders, NULL keys, or fan-out joins. Hand review misses edge cases.
Warehouse optimizers suggest plans, but they do not pay an adversary to
prove a rewrite wrong before it ships.

## Wedge

1. Free GitHub pull request check: SQL text and schema only, no warehouse
   credentials, no customer rows. It returns a receipt: same rows on
   adversarial databases, logical work before and after, Red verdict.
2. Hosted gateway for teams that want hard queries checked as a service.
3. Paid subnet jobs for queries local transforms cannot crack, where Blue
   and Red miners compete and the receipt settles the result.

## Price hypothesis, not a promise

Longer economics live in docs/GTM_AND_MAINNET.md. My working hypothesis:
free pull request check, then flat per-repo pricing for hosted jobs, with
paid hard-query jobs priced per verified rewrite audit. I will not anchor
price to claimed warehouse savings until a team measures its own bill
before and after, because logical work is a proxy, not a bill.

## How bounties get funded

Today, on testnet, bounty payable comes only from slash actually
collected from a broken Blue holdback bond. That rule stops fresh-Blue
self-attack farming. In a paid product, job fees would fund the audit:
part to the winning Blue, part to Red bounty pool, part to treasury or
buyback through the escrow design. The escrow contract is compiled and
undeployed, so I claim no fee flow today.

## Why miners come

Blue miners earn for rewrites that survive. Red miners earn for tiny
counterexamples. Both skills are useful outside crypto: query tuning and
property-based falsification. The wallet-free rehearsal in
docs/INDEPENDENT_MINER_TRIAL.md lets a miner test the loop before any
registration.

## Roadmap, in order

1. Land one independent miner earning non-zero weight, publish either way.
2. Continuous validator rounds with signing-key risk stated plainly.
3. Measure Postgres parity with a real database before claiming it.
4. Richer task bank and per-target Red commits.
5. Deploy escrow on testnet only after precompile interfaces are verified.
6. Price mainnet lock only with live numbers and proven paid demand.

## What I will not claim

No fake customers, pilots, revenue, or savings. No formal equivalence
proof. No mainnet. Testnet proof is real and labelled; product demand is
still to prove.
