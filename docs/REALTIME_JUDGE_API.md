# SameRows realtime judge API

Realtime validator round for judges: submit a rewrite, server runs it
in the DuckDB sandbox on seeded hidden databases, Red hunts a
counterexample, slash and funded bounty settle through the real
mechanism, dry-run weights and a receipt come back.

Honest scope: **dry-run weights only. No chain transaction, no wallet,
no secrets.** The site falls back to a labelled browser simulation if
this API is unreachable.

## Endpoints

- `GET /health` — status, DuckDB version/pin, config hash, rate limit
- `GET /judge/task` — DDL, original SQL, allowed tables
- `POST /judge/round` — `{rewrite_sql, bond_r}` (bond 0 to 0.5)

Rate limit: 10 rounds / 60s per client IP
(`SAMEROWS_JUDGE_RATE_LIMIT`, `SAMEROWS_JUDGE_RATE_WINDOW_S`).
CORS: `https://samerows.pages.dev` only
(`SAMEROWS_CORS_ORIGINS`, comma separated).

## Deployed status (25 Dec 2026)

Live at https://samerows-api.duckdns.org on the existing EC2
instance, systemd service `samerows-judge-api` on 127.0.0.1:8791
behind Caddy, DuckDB 2.0.1 pinned. Health checked 25 Dec 2026:
`GET https://samerows-api.duckdns.org/health` returned status ok,
pin error null, dry-run weights only. Site
https://samerows.pages.dev is wired to this origin.

After pushing mechanism changes (for example the break-stake
floor), update EC2 before quoting realtime bounty numbers:

```bash
cd /opt/samerows && sudo -u samerows git pull --ff-only
sudo systemctl restart samerows-judge-api
curl -s http://127.0.0.1:8791/health
curl -s https://samerows-api.duckdns.org/health
```

Restart only `samerows-judge-api`. Do not restart AjoShield,
CounterCall, SpecToCart or Caddy for this update. Confirm the
health config_hash changed after a mechanism change, then re-run
Good / Buggy-established / Buggy-fresh on the site.

## EC2 deploy (existing instance, beside AjoShield/CounterCall)

DuckDB pin: the API refuses rounds on version mismatch. EC2 must run
the pinned version in `requirements.txt` (duckdb 2.0.1), or set
`SAMEROWS_PINNED_DUCKDB_VERSION` to the installed version and state
that version wherever numbers are quoted. Do not mix.

```bash
sudo useradd --system --home /opt/samerows samerows || true
sudo git clone https://github.com/alexowoade/samerows /opt/samerows
cd /opt/samerows
sudo -u samerows python3 -m venv .venv
sudo -u samerows .venv/bin/pip install -r requirements.txt
curl -s http://127.0.0.1:8791/health || true
```

systemd unit `/etc/systemd/system/samerows-judge-api.service`:

```ini
[Unit]
Description=SameRows realtime judge API (dry-run weights)
After=network.target

[Service]
User=samerows
WorkingDirectory=/opt/samerows
Environment=SAMEROWS_CORS_ORIGINS=https://samerows.pages.dev
Environment=SAMEROWS_JUDGE_RATE_LIMIT=10
ExecStart=/opt/samerows/.venv/bin/uvicorn gateway.judge_api:app --host 127.0.0.1 --port 8791
Restart=on-failure
MemoryMax=512M

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now samerows-judge-api
curl -s http://127.0.0.1:8791/health
```

## DuckDNS + Caddy

1. Create DuckDNS subdomain, e.g. `samerows-api`, point it at the EC2
   public IPv4. Update it whenever the EC2 IP changes (no updater is
   installed; same manual step as ajoshield-api).
2. Add to the Caddyfile (do not disturb existing sites):

```caddyfile
samerows-api.duckdns.org {
    reverse_proxy 127.0.0.1:8791
}
```

```bash
sudo systemctl reload caddy
curl -s https://samerows-api.duckdns.org/health
```

## Wire the site

In `site/index.html` set:

```js
var SAMEROWS_API_BASE = "https://samerows-api.duckdns.org";
```

Then commit, push, redeploy Pages. Empty string = browser fallback
only, labelled in the verdict. Verify live: run Good (SURVIVES),
Buggy established (BROKEN, bounty payable), Buggy fresh (BROKEN,
bounty escrowed, payable 0).

## Update / rollback

```bash
cd /opt/samerows && sudo -u samerows git pull --ff-only
sudo systemctl restart samerows-judge-api
curl -s http://127.0.0.1:8791/health
```

Rollback: `git checkout <previous-sha>` in /opt/samerows, restart
only `samerows-judge-api`. Never restart AjoShield/CounterCall for
this service.
