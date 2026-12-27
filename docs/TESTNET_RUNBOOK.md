# SameRows Testnet Runbook

No step spends real money. Testnet only.

## Verified 19 Dec 2026 against installed bittensor 11.3.15

- `btcli --version` -> 11.3.15. Testnet reachable via SDK, block 8693830.
- `btcli subnets create-cost --network test --json` -> 1.0 test TAO at
  that moment. Cost fluctuates and creation is rate-limited network-wide.
- Wallet: `btcli wallet create -w samerows_dev -H validator`, then
  `btcli wallet new-hotkey -w samerows_dev -H miner_blue` (and miner_red).
  Mnemonics print to the terminal. They are written down offline by Alex
  and never pasted in chat or stored in this repo.
- Balance: `btcli wallet balance samerows_dev --network test`
- Create subnet: `btcli subnets create --network test -w samerows_dev -H validator`
- Activate: `btcli hparams start` (not the older start-call name).
- Register neuron: `btcli subnets register --netuid <NETUID> --network test -w <wallet> -H <hotkey>`
  Check `btcli subnets burn-cost` first. Each miner from its own coldkey
  where emission rules require it.
- Weights from validator code: `bt.set_weights(netuid, {uid: weight},
  wallet=name, hotkey=name, network="test")`. neurons/chain.py wraps
  this with dry-run default and a mainnet refusal guard.

## Dates to plan against

- Checkpoint 2 (working prototype): ends 22 Dec 2026 per secondary
  listings. Submit the local prototype honestly if mandatory. Never
  claim a NetUID we do not have.
- Final: conflicting 12 Jan and 19 Jan 2027 dates are published. Plan to
  12 Jan 2027 until organizers confirm the later date.

## Steps in order

1. HackQuest registration and GitHub repo creation in Alex's browser.
2. Push this repo from Alex's PC (zip download, unzip, git init, push).
3. Wallet creation on Alex's PC only, one command at a time, mnemonic
   safety first. Send back only public addresses, never mnemonics.
4. Testnet TAO: faucet route is the Bittensor Discord testnet faucet
   channel. External message, exact text approved by Alex before sending.
   Need at least create-cost (1.0 test TAO when checked) plus neuron
   registration burns and fees, so request a buffer.
5. Check create-cost again immediately before creating. Create subnet,
   record NetUID, activate with hparams start, register neurons.
6. Run miner and validator services, log every round receipt so judges
   can replay scoring. Set weights dry-run first, then live on testnet.
7. Checkpoint and final submissions: repo, demo video, pitch/GTM, live
   testnet NetUID, AI-assistance and pre-existing-work disclosure. Both
   repo and demo links on the submission page. Submit a day early,
   then freeze until winners are announced.

## Mainnet-grade testnet configuration (adopted 19 Dec 2026)

Checked against Tensile (testnet NetUID 680, dual mechanisms live) and
Herdcast (testnet NetUID 670). SameRows matches the on-chain rigor, not
the vertical. Order matters; each live step only on Alex's word.

1. Create subnet, record NetUID, activate (`btcli hparams start`).
2. `max_allowed_uids` to 128 first (Yuma rule: UIDs x mechanisms <= 256).
3. Native dual mechanisms live: `btcli hparams mechanisms count
   --netuid <NETUID> --value 2 -w samerows_dev --network test`.
   mechid 0 = Blue optimizers, mechid 1 = Red falsifiers. Changing the
   count resets the split to equal 50/50, which is what we want; verify
   with `btcli hparams mechanisms emissions --netuid <NETUID>`.
   Count and split changes are rate-limited to once per 7,200 blocks,
   first change always allowed.
4. Commit-reveal weights on: `btcli hparams set --netuid <NETUID>
   --name commit_reveal_weights_enabled --value true` (verify exact
   name/value form against btcli 11.3.15 help before running).
5. Subnet identity set on chain (name SameRows, description, repo URL).
6. Separate miner coldkeys funded by the operator (all neurons
   operator-run): `miner_blue` and `miner_red` as
   their own wallets, funded by transfer from samerows_dev, registered
   from those coldkeys. Zero owner-miner overlap.
7. Validator sets two weight rows per round: Blue weights on mechid 0,
   Red bounties on mechid 1 (neurons/chain.py takes mechid; validator
   returns blue_weights_mechid_0 and red_weights_mechid_1).
8. After NetUID proof: minimal SameRowsEscrow on Subtensor EVM testnet
   (chain 945) calling IGamma/IMetagraph precompiles to settle paid
   optimization jobs, plus no-row-data GitHub PR check. Phase 2, only
   after dual-mechanism weights are proven live.

## Live deployment log

- 19 Dec 2026: subnet created on Bittensor testnet. NetUID 746,
  registered block 8696671, price 1.0 test TAO, fee 0.001731779,
  registration tx 8696671-0006, owner coldkey
  5F1Q81ifnPoxwajiwxiw9M37RYSaoVpiCbXchbPYQxbqHxk7.
- 19 Dec 2026: subnet 746 activated, extrinsic 8696937-0006,
  fee 0.000172344 test TAO. Start delay was 0 blocks.
- 19 Dec 2026: max_allowed_uids set 256 -> 128, extrinsic 8696978-0006,
  fee 0.000146412 test TAO. Mechanism count set to 2 live,
  extrinsic 8697044-0006,
  fee 0.000317786 test TAO. mechid 0 Blue, mechid 1 Red.
- 19 Dec 2026: emission split none (equal 50/50). Commit-reveal
  weights already True. Subnet identity set on chain (SameRows,
  GitHub repo, contact, description), extrinsic 8697073-0006.
- 19 Dec 2026: miner_blue coldkey
  5EPPCH5hED85eb4LdgxTNyNo4KK8CX68iyt5DcPuhns4jsZq, hotkey
  5DWeyqoJV4AKFXH7kDbyefFdg3pGS5JbMHpivrQHTJ6h4zdD, funded 1 test TAO
  (extrinsic 8697101-0006), registered extrinsic 8697112-0007,
  burn 0.431935676. miner_red coldkey
  5GbNW7HEKxWfdDkfCKZemEdTnm55NfwqE3WUtkoSSNhJFT7j, hotkey
  5G1VhiJVdHvumAXKVueNGHDPqWotBeU2s8uxeU5JGGq7f852, funded 1 test TAO
  (extrinsic 8697105-0006), registered extrinsic 8697118-0007,
  burn 0.536952979.
- 19 Dec 2026 metagraph block 8697120: neurons 3/128. UID 0
  validator (owner hotkey
  5DhvWCraWcLvH2UEjbNR24Kvpz5wU69cTVEpX9fBxEX9ZRCz), UID 1 blue,
  UID 2 red. Tempo 360 blocks, commit-reveal True, identity live.
- 19 Dec 2026: validator weight rows committed live. Mechid 0
  (Blue) UID 1 weight 1.0, extrinsic 8697130-0006. Mechid 1 (Red)
  UID 2 weight 1.0, extrinsic 8697134-0006. Reveal round 34969760.
- 19 Dec 2026: Layers 1+2 implemented in code (security fixes,
  burn-sink capped weights, saving floor, ratchet, coldkey cap/debt,
  commit-reveal state machine). No chain change. Pending owner
  action for Alex on his PC: consider mechanism split 80/20
  (Blue/Red) via btcli hparams mechanisms emissions; verify exact
  command form with --help first. Current live split stays 50/50.
- 19 Dec 2026: Layers 3+4 plus Layer 2 edge cases implemented in
  code (scan-input logical work, sandbox/AST hardening, Blue
  self-verifying search, Red synthesizer, crowded-Blue bounty
  scaling, burn-in ramp). No chain change. Pending owner action:
  80/20 mechanism split after rate-limit window clears around
  block 8704244; verify btcli form with --help first. Live split
  stays 50/50 until then.
- 19 Dec 2026: Section 1 audit fixes + Layer 5 in code (role-aware
  debt settlement closing cross-mechanism weight leakage, canonical
  alias normalization before commutative sort, union/decorrelation
  soundness, worker FSIZE/CPU rlimits, btauth/1 auth, active
  validator loop, smoke/live-round scripts). No chain change;
  80/20 split still pending owner action after block ~8704244.
- 19 Dec 2026: live round live003 end to end on NetUID 746. Blue
  UID 1 work 2208 -> 944, score 0.572464; mechid 0 weights
  {1: 0.572464, 0: 0.427536} extrinsic 8697990-0008; mechid 1
  {0: 1.0} extrinsic 8697993-0008; receipt hash
  6f9c2bc82dc4ec269999bc3c615465a99a58aeecd944ecd7224f01c2843e818a
  (docs/LIVE_ROUND_003.json). That receipt was unsigned with a
  block-number tag; signer wiring, real substrate block hash and
  --discover identity merge patched after, so later rounds sign
  receipts, seed from the real hash and bind coldkeys. Next
  operator steps: post-reveal smoke snapshot, 80/20 split after
  block ~8704244.
