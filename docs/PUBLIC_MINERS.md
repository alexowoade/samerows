# Public persistent miners (NetUID 746)

Status 27 Dec 2026: DEPLOYED. UID 1 (Blue) and UID 2 (Red) run
on the EC2 host as systemd services and are reachable by any
validator at fresh ServeAxon endpoints:

- Blue: http://13.60.95.31:8091/health ok, ServeAxon extrinsic
  8753335-0009
- Red: http://13.60.95.31:8092/health ok, ServeAxon extrinsic
  8753339-0007
- No wallet keys on EC2; ServeAxon was signed from the operator
  PC (safer variant below). Validator auth on, DuckDB 2.0.1 pin.
- Revealed mechid 0 weights read back from chain after live011:
  UID 1 0.029298, UID 0 0.970702.
- live012 failed honestly: public Red /red/commit HTTP 500,
  substrateinterface missing on EC2. Fixed with
  substrate-interface 1.9.0 in the EC2 venv (required wherever
  SAMEROWS_REQUIRE_AUTH=true), miners restarted only.
- live013: public Red broke staged buggy Blue, bounty payable
  0.02 mechid 1 UID 2, slash collected 0.025, extrinsics
  8753651-0006 / 8753654-0006.
- Check anytime: `python scripts/verify_live_testnet.py
  --require-applied --require-axons` (read-only, no wallet).

The design notes below remain the operating record. Continuous
unattended validator rounds are still not running; the miners
being public does not claim otherwise.

## Design and safety

- Host: the existing EC2 judge-API host. Miners are separate
  systemd services (`deploy/public-miners/*.service`), ports 8091
  (Blue) and 8092 (Red), each `MemoryMax=512M`. Check free disk
  and RAM before enabling: the judge API already runs there.
- ServeAxon advertises `ip:port` only. Validators dial
  `http://ip:port`; a DuckDNS/Caddy HTTPS name cannot be the axon
  endpoint. Caddy is optional, health checks only
  (`deploy/public-miners/Caddyfile.example`).
- Validator auth is required, and substrate-interface must be
  installed in the miner venv or authenticated commits 500
  (live012): `SAMEROWS_REQUIRE_AUTH=true` with
  `SAMEROWS_VALIDATOR_HOTKEYS` set to validator-permit hotkeys.
  An empty allowlist authorizes nobody. Unauthenticated requests
  to commit/reveal endpoints get 403.
- DuckDB pin env is required on every miner process:
  `SAMEROWS_PINNED_DUCKDB_VERSION` must match the installed
  DuckDB (2.0.1 on EC2, 1.4.1 on the operator PC). A missing pin
  made Red silently return no counterexample on 27 Dec 2026.
- Hotkey risk, stated plainly: publishing ServeAxon is signed by
  the miner hotkey, so each miner hotkey private key must exist
  on the server (or the publish step runs from the PC and only
  the server process is public). A leaked miner hotkey lets an
  attacker impersonate that miner and repoint its axon; it does
  not give coldkey funds. Never copy a coldkey private key or
  mnemonic to EC2. Server wallet = miner hotkey + coldkey public
  key only, files mode 600, dedicated `samerows` user.
- Safer variant: run miners public on EC2, but run
  `scripts/serve_axon.py --live` from the operator PC where the
  hotkeys already live. Then no hotkey private key goes to EC2
  at all. Re-publish only when the IP/port changes (serving is
  rate-limited on chain).

## Operator steps (each on explicit word)

1. On EC2: create `samerows` user, install units and env files
   from `deploy/public-miners/`, open security-group ports
   8091/8092, start both services, check `/health` on each.
2. From the PC (dry-run first, then live with confirm env):
   `python scripts/serve_axon.py --wallet miner_blue --hotkey blue --ip <EC2_PUBLIC_IP> --port 8091`
   and the same for `miner_red`/`red` on port 8092.
3. Verify: `python scripts/verify_live_testnet.py --require-axons`
   and one validator round with `--discover` (no `--blue/--red`
   overrides) so endpoints come from the metagraph.
4. Update README/PROOF/site only after step 3 passes, with the
   advertised endpoints and the verify output block.
