# SameRowsEscrow contract

`SameRowsEscrow.sol` is a minimal, single-file, no-imports Solidity
`^0.8.24` escrow for paid SameRows optimization jobs.

**Status: compiled, NOT deployed.** Deployment is pending Alex's
explicit word and funds. The intended first target is the
Subtensor EVM testnet, chain **945**; mainnet is a separate,
later decision (see `docs/GTM_AND_MAINNET.md`). Nothing in this
folder has been sent to any chain, and no key has been used.
The runbook below is preparation only: do not run the deploy or
settle steps without Alex's explicit word for that step.

## What it does

- `open(jobId, queryHash, timeoutSeconds)` payable (alias
  `lock(...)`): a payer locks a fee against the query hash (SQL +
  schema DDL, known before work starts). `timeoutSeconds >= 60`
  required (`TimeoutTooShort` below that). Job IDs are single-use.
  Payee and receipt hash do not exist at open time.
- `settle(jobId, payee, receiptHash)`: only the `validator`
  address (`onlyValidator`), supplying the winning payee and the
  verification receipt hash. The fee splits by basis points:
  `buybackBps` to the buyback address, `treasuryBps` to the
  treasury, the remainder (`10000 - treasuryBps - buybackBps`)
  to the payee.
- `refund(jobId)`: after the deadline, anyone may trigger it; the
  full amount returns to the payer.
- `subnetState(netuid)` / `metagraphHotkey(netuid, uid)` views:
  read via the assumed precompiles. Read-only, never in the money
  path.
- Owner can rotate the validator, routing addresses/split, and
  the optional precompile addresses. Events cover
  lock/settle/refund and every admin change. A reentrancy guard
  (`nonReentrant`, `_lock` 1 = free / 2 = entered) wraps the
  money path, state is updated before any transfer
  (checks-effects-interactions in `settle`/`refund`), and
  zero-amount legs are skipped.

## What it does not do

- It records the validator-supplied receipt hash only. Whether
  the receipt stands for a genuinely verified rewrite is the
  validator's off-chain attestation; the contract cannot re-run
  SQL.
- `IMetagraph` (assumed precompile **0x0802**) / `IGamma`
  (assumed precompile **0x0814**) are **interface assumptions,
  labelled TO CONFIRM in the source**. Both addresses and both
  ABIs are **TO CONFIRM via `btcli evm abi`** and live chain
  docs/source before any deployment; no claim is made that
  either address or ABI is correct today. Nothing in the money
  path calls them; they are read-only passthrough helpers, and
  the owner can override the addresses via `setPrecompiles`
  once confirmed.
- No upgradeability, no pausing, no partial settlement, no
  ERC-20 support: native token only, deliberately small enough
  to audit in one sitting.

## Compile check (done 20 Dec 2026)

No `solc` or `forge` was on the build machine, so the contract
was compiled with `py-solc-x` in a throwaway venv under `/tmp`
(nothing installed into the repo environment):

```bash
python3 -m venv /tmp/samerows-solc-venv
/tmp/samerows-solc-venv/bin/pip install py-solc-x
/tmp/samerows-solc-venv/bin/python - <<'PY'
import pathlib, solcx
solcx.install_solc("0.8.24")
src = pathlib.Path("contracts/SameRowsEscrow.sol").read_text()
out = solcx.compile_source(
    src, output_values=["abi", "bin", "bin-runtime"],
    solc_version="0.8.24")
for name, art in out.items():
    print(name, len(art["abi"]), len(art["bin"]))
PY
```

Result: **compiled clean, no errors, no source changes needed.**
`SameRowsEscrow`: 44 ABI entries, creation bytecode 10621 bytes,
runtime bytecode 9389 bytes. `IMetagraph` (3 functions) and
`IGamma` (2 functions) compile as interfaces with empty
bytecode, as expected. This is a compile check only: no local-EVM
behavioural test suite has been run yet, and nothing was
deployed. Static source checks for the money-path invariants
live in `tests/test_escrow_site_parity.py`.

## Deployment runbook (testnet chain 945, DO NOT RUN without Alex's word)

Prerequisites Alex must supply/decide first: deployer account
with testnet funds, and the `validator`, `treasury`, `buyback`
EVM addresses plus `treasuryBps` / `buybackBps` (sum <= 10000).
Never paste a private key or mnemonic into chat, a file in this
repo, or a command that gets logged; use the wallet/tool's own
signing flow.

### 1. Confirm the precompile addresses and ABIs (TO CONFIRM)

The 0x0802 / 0x0814 assumptions must be checked against the live
chain before deployment. With btcli installed and pointed at
testnet, dump the precompile ABIs:

```bash
btcli evm abi metagraph --network test
btcli evm abi gamma --network test
```

If your btcli version names these differently, check
`btcli evm abi --help` first and use the metagraph and
gamma/emissions entries it lists; record the exact commands you
ran. Compare the returned addresses and function signatures
against `IMetagraph` / `IGamma` in `SameRowsEscrow.sol`. If they
differ, either fix the interfaces/constants in source and
recompile, or deploy as-is (money path unaffected) and call
`setPrecompiles(metagraph, gamma)` as owner with the confirmed
addresses. Do not claim 0x0802 / 0x0814 are correct until this
step has actually been run and its output recorded here.

### 2. Compile and record the artifact

Use the compile commands above (solc 0.8.24) or, if Foundry is
available on the deploy machine:

```bash
forge build --contracts contracts --use 0.8.24
```

Record the compiler version, creation/runtime bytecode sizes,
and the constructor arguments you are about to use. Sanity-check
the ABI contains `open(bytes32,bytes32,uint64)` payable,
`settle(bytes32,address,bytes32)`, and `refund(bytes32)`.

### 3. Deploy to chain 945

Chain ID **945** is the Subtensor EVM testnet. Confirm the RPC
endpoint and chain ID in your wallet/tool before signing (the
wallet must show chain 945, not mainnet 964 or any other
network). Constructor:

```text
SameRowsEscrow(
  validator_   = <validator EVM address from Alex>,
  treasury_    = <treasury EVM address from Alex>,
  buyback_     = <buyback EVM address from Alex>,
  treasuryBps_ = <e.g. 1000 for 10%>,
  buybackBps_  = <e.g. 1000 for 10%>
)
```

Example with Foundry (key handling stays in Foundry's keystore;
do not put a raw key on the command line):

```bash
forge create contracts/SameRowsEscrow.sol:SameRowsEscrow \
  --rpc-url <testnet-rpc-url> --chain 945 \
  --account <foundry-keystore-account> \
  --constructor-args <validator> <treasury> <buyback> \
    <treasuryBps> <buybackBps>
```

Record the deployed address and deployment tx hash here and in
`docs/PROOF.md` only after the transaction is confirmed on
chain 945.

### 4. Verify the deployment before any money moves

- Read back `owner()`, `validator()`, `treasury()`, `buyback()`,
  `treasuryBps()`, `buybackBps()` and check they match the
  intended values.
- Read `METAGRAPH_PRECOMPILE()` / `GAMMA_PRECOMPILE()`; if step 1
  confirmed different addresses, call `setPrecompiles(...)` as
  owner and read `metagraph()` / `gamma()` back.
- Only then test the read-only passthroughs
  (`metagraphHotkey(746, 1)`, `subnetState(746)`); a revert here
  means the assumed ABI/address is wrong, not that the escrow
  money path is broken. Fix via `setPrecompiles` or a source
  correction, and record what the chain actually returned.

### 5. Open -> settle smoke test settling the live005 receipt

First real exercise, testnet funds only, tiny amount. It settles
against the already-issued live005 round receipt so the on-chain
record ties to a real, checkable off-chain proof:

- Round: `live005`, NetUID 746 Bittensor testnet.
- Receipt hash: `0x568745406c069b94cde235aa283c8cd79177b4999ec007a3592d2f4d2b45c79f`
  (summary in `docs/LIVE_ROUND_005.json`; weights mechid 0
  `{1: 0.5509433962264151, 0: 0.4490566037735849}`, mechid 1
  `{0: 1.0}`, extrinsics `8700112-0006` / `8700115-0006`).
- `queryHash`: sha256 of the job's SQL + schema DDL, computed
  off-chain by the payer before opening (the contract only
  requires it non-zero; keep the preimage with the job record so
  anyone can rehash it).
- `jobId`: a fresh single-use bytes32, e.g.
  `cast keccak "samerows-live005-smoke-1"`.

```bash
# payer opens (timeout >= 60s; use a generous window, e.g. 86400)
cast send <escrow-address> \
  "open(bytes32,bytes32,uint64)" <jobId> <queryHash> 86400 \
  --value <tiny-testnet-amount> \
  --rpc-url <testnet-rpc-url> --chain 945 \
  --account <payer-keystore-account>

# validator settles to the payee, attesting the live005 receipt
cast send <escrow-address> \
  "settle(bytes32,address,bytes32)" <jobId> <payee-address> \
  0x568745406c069b94cde235aa283c8cd79177b4999ec007a3592d2f4d2b45c79f \
  --rpc-url <testnet-rpc-url> --chain 945 \
  --account <validator-keystore-account>
```

### 6. Verify settlement

- `jobs(jobId)` reads back status `Settled` (2), the payee, and
  receipt hash `0x56874540...c79f`.
- The `JobSettled` event shows `payeeAmount`, `buybackAmount`,
  `treasuryAmount` summing to the locked amount, split by the
  configured bps.
- Payee/buyback/treasury balances increased by exactly those
  amounts (minus the sender's gas, which the validator pays).
- Negative checks worth one testnet run each: `settle` from a
  non-validator reverts `NotValidator`; `open` with
  `timeoutSeconds` 59 reverts `TimeoutTooShort`; a second
  `open` with the same `jobId` reverts `JobExists`; `refund`
  before the deadline reverts `DeadlineNotReached`, and after
  it returns the full amount to the payer.
- Record tx hashes, block numbers, and the read-back values in
  `docs/PROOF.md`. Until that record exists, the honest status
  stays: compiled, not deployed, no escrow settlement has
  happened on any chain.
