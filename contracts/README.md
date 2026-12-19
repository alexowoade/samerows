# SameRowsEscrow contract

`SameRowsEscrow.sol` is a minimal, single-file, no-imports Solidity
`^0.8.24` escrow for paid SameRows optimization jobs.

**Status: NOT deployed.** Deployment is pending Alex's explicit word
and funds. The intended first target is the Subtensor EVM testnet,
chain **945**; mainnet is a separate, later decision (see
`docs/GTM_AND_MAINNET.md`). Nothing in this folder has been sent to
any chain, and no key has been used.

## What it does

- `open(jobId, queryHash, timeoutSeconds)` payable (alias
  `lock(...)`): a payer locks a fee against the query hash (SQL +
  schema DDL, known before work starts). `timeoutSeconds >= 60`
  required. Job IDs are single-use. Payee and receipt hash do not
  exist at open time.
- `subnetState(netuid)` view: reads emission/alpha price via the
  assumed IGamma precompile. Read-only, never in the money path.
- `settle(jobId, payee, receiptHash)`: only the `validator` address,
  supplying the winning payee and verification receipt hash. The fee
  splits by basis
  points: `buybackBps` to the buyback address, `treasuryBps` to the
  treasury, the remainder to the payee.
- `refund(jobId)`: after the deadline, anyone may trigger it; the full
  amount returns to the payer.
- Owner can rotate the validator, routing addresses/split, and the
  optional precompile addresses. Events cover lock/settle/refund and
  every admin change. A simple reentrancy guard wraps the money path,
  state is updated before any transfer, and zero-amount legs are
  skipped.

## What it does not do

- It records the validator-supplied receipt hash only. Whether the receipt stands for
  a genuinely verified rewrite is the validator's off-chain
  attestation; the contract cannot re-run SQL.
- `IMetagraph` (assumed precompile **0x0802**) / `IGamma` (assumed
  precompile **0x0814**) are **interface assumptions, labelled as such
  in the source**. Both addresses and both ABIs are **TO CONFIRM via
  `btcli evm abi`** and live chain docs/source before any deployment;
  no claim is made that either address or ABI is correct today.
  Nothing in the money path calls them; they are read-only passthrough
  helpers, and the owner can override the addresses once confirmed.
- No upgradeability, no pausing, no partial settlement, no ERC-20
  support: native token only, deliberately small enough to audit in
  one sitting.

## Compile check

No `solc` or `forge` was available on the build machine when this was
written, and no heavy toolchain was installed for it, so this is a
syntax review only, not a compile. Before any deployment: compile
with solc 0.8.24+, run a test suite against a local EVM (lock/settle
split math, refund timing, wrong-hash and wrong-caller reverts,
reentrancy attempt), confirm the 0x0802/0x0814 precompile addresses and ABIs via `btcli evm abi` on chain 945,
and get the validator/treasury/buyback addresses from Alex.
