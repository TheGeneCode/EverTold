# Strategy: Tailscale Funnel and own-reverse-proxy as production ingress options

**Verify:** `just check-fast`
**Queue:** not fit (the Verify gate deselects the `ops` marker, and every test this feature adds or changes is `ops`-marked, so a green `check-fast` proves nothing about a phase; phase 1 also needs a check on the live Cloudflare server and phase 2 a live Funnel smoke test with a real tailnet). Run each phase with /implement-plan.

## Before queueing

Not queued. Human steps, in order:

1. After phase 1 is merged and has reached the running server: run `just nas-deploy -Force` once (or
   `just prod-rebuild` on the server). Then confirm `cloudflared` is listed in
   `docker compose $(bash scripts/prod-compose-args.sh) ps`. **Why:** the first automatic update after the
   split runs the *old* `nas-update.sh`, which brings the stack up with only
   `docker-compose.yml` + `docker-compose.prod.yml`. The old `cloudflared` container keeps
   running as an orphan, so the site stays up. But `app` is recreated with
   `EVERTOLD_TRUSTED_PROXY=off`, so every visitor shares one rate-limit bucket. The deploy
   stamp then matches, and later runs no-op until the next push.
2. Phase 2 smoke test (needs a Tailscale account): see that phase's Verification.

## Overview

Today `docker-compose.prod.yml` does three jobs: production hardening, the Cloudflare Tunnel
ingress, and the backup sidecars. So a family without a domain on Cloudflare DNS gets no
production profile, and no backups, unless they write their own compose file. This feature
splits that file. `docker-compose.prod.yml` becomes the **ingress-agnostic** production overlay
(hardening + backups). Each way in gets its own small overlay:
`docker-compose.cloudflare.yml` (default, unchanged behaviour), `docker-compose.tailscale.yml`
(Tailscale Funnel: free `*.ts.net` HTTPS address, no domain, no DNS) and
`docker-compose.proxy.yml` (your own Caddy/nginx/Traefik, app published on `127.0.0.1` only).
One `.env` setting, `EVERTOLD_INGRESS`, picks the overlay. A single helper,
`scripts/prod-compose-args.sh`, turns it into `-f` arguments for every recipe and deploy script.
The work is phased for size: core split (behaviour-preserving), new overlays, then docs.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| How ingress varies | Layered `-f` overlay per ingress, not compose `profiles:` | A profile cannot change the app's forced `EVERTOLD_TRUSTED_PROXY`; overlays can, and each ingress's `:?` secret guard only parses when its file is loaded. Zero duplication: hardening lives once in `prod.yml`. |
| Selecting the overlay | `EVERTOLD_INGRESS` in `.env` (default `cloudflare`), resolved by `scripts/prod-compose-args.sh` | Existing Cloudflare installs need no `.env` change. One resolver, so no script hand-rolls the file list. |
| Where the resolver runs | Unprivileged, in a command substitution *outside* `sudo` | The NAS sudoers grant elevates **only** the docker binary (`docs/ops/UPDATE.md`, guarded by `test_update_md_sudoers_block_matches_the_script`). A sudo'd wrapper script would need a new grant to run a script from a git clone as root. |
| `prod.yml` alone (no overlay) | Forces `EVERTOLD_TRUSTED_PROXY=off`, publishes no port, runs no ingress | Fail-safe: locked out, never exposed. Restore drill and `nas-checkpoint.ps1` use exactly this (app-only operations). |
| Tailscale networking | Userspace mode (image default), `TS_AUTH_ONCE=true`, serve config proxies to `http://app:8000` | No `cap_add`/`/dev/net/tun` on a NAS. `TS_AUTH_ONCE` stops a re-login on every start, which would fail once the auth key expires. |
| Tailscale trust | Forced `forwarded`, hops forced `1` | Verified in `ipn/ipnlocal/serve.go`: Serve **replaces** `X-Forwarded-For` with the caller's address (`Header.Set`, one entry). A spoofed chain from the caller never survives. |
| Proxy trust | Forced `forwarded`; hops left to `.env` | One proxy → `1` (the default); a CDN in front of your proxy → `2`. |
| Proxy port binding | `127.0.0.1` hard-coded; only the port number is configurable | `forwarded` believes `X-Forwarded-For`. A LAN-reachable port would let anyone forge an address past the rate limits. |
| Tailscale state | Bind mount `./tailscale-state` (gitignored), not under `./data` | Holds the node's private key. It stays out of restic snapshots. Losing it only means logging in again. |

## Architecture Overview

```
docker-compose.yml               base (unchanged)
docker-compose.override.yml      dev port (unchanged)
docker-compose.prod.yml          hardening + litestream + backup; TRUSTED_PROXY forced off
docker-compose.cloudflare.yml    NEW (phase 1): cloudflared + TRUSTED_PROXY=cloudflare
docker-compose.tailscale.yml     NEW (phase 2): tailscale sidecar + forwarded/1
docker-compose.proxy.yml         NEW (phase 2): 127.0.0.1 port + forwarded
ops/tailscale/serve.json         NEW (phase 2): Serve + Funnel config
scripts/prod-compose-args.sh     NEW (phase 1): EVERTOLD_INGRESS -> "-f ... -f ... -f ..."
backend/tests/compose_support.py         NEW (phase 1): shared `docker compose config` helpers
backend/tests/test_ops_compose_ingress.py NEW (phase 1, extended phase 2)
backend/tests/test_prod_compose_args.py   NEW (phase 1, extended phase 2)
```

Prod command everywhere: `docker compose $(bash scripts/prod-compose-args.sh) <verb>`.

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/tests/test_ops_compose.py` `_run_compose`, `_ensure_repo_root_env_file` | Moved into `compose_support.py`, not copied |
| `backend/tests/script_support.py` `BASH`, `posix_path` | Running the bash helper from pytest on Windows |
| `docker-compose.prod.yml` `cloudflared` block | Moved verbatim (pin, comments, limits) into `docker-compose.cloudflare.yml` |
| `scripts/prod-profile-check.sh` stub/`create --no-build` pattern | Looped over every ingress overlay |
| `docs/ops/HARDENING.md` § Deployment shapes table | Already lists Tailscale Serve/Funnel and own-proxy values. Docs point there. |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `tailscale-proxy-ingress-options-phase-01.md` | Split prod compose + ingress selector | `prod.yml` ingress-agnostic, `cloudflare.yml` overlay, `prod-compose-args.sh`, every script/recipe on the helper, tests. No behaviour change for Cloudflare installs. | — |
| 2 | `tailscale-proxy-ingress-options-phase-02.md` | Tailscale Funnel + own-proxy overlays | Two new overlays, serve config, selector accepts them, tests, `.env.example`/CONFIGURATION rows | 1 |
| 3 | `tailscale-proxy-ingress-options-phase-03.md` | Docs: set up either way | DEPLOY.md route choice with Cloudflare / Tailscale / own-proxy setup; every runbook on the new command; HARDENING/ARCHITECTURE/VPS-MIGRATION/README/CHANGELOG | 2 |

## Deferred / Out of Scope for v1

- Tailnet-only Tailscale Serve (no Funnel). Every viewer would need the Tailscale app, which is against
  the elder-first invariants. Advanced users can delete the `AllowFunnel` key from the serve config.
- Running a reverse proxy *inside* this compose project (a Caddy service). The proxy overlay
  assumes a proxy on the host. A containerised proxy on another network is a docs breakout only.
- OAuth-client / tagged-device Tailscale auth. Docs use an auth key plus "Disable key expiry".
- Unraid/TrueNAS templates (separate parking-lot idea).

## End-to-End Verification

1. `just check-fast` then `just test-api-ops` green after each phase.
2. `bash scripts/prod-profile-check.sh` (Docker daemon required) passes for every overlay.
3. Cloudflare server after phase 1: see `## Before queueing` step 1, then
   `curl -fsS https://<hostname>/api/health` and, from another LAN device,
   `curl http://<server-lan-ip>:8081/api/health` must be refused.
4. Tailscale (phase 2 smoke test): a fresh test box with `EVERTOLD_INGRESS=tailscale` reaches
   `https://evertold.<tailnet>.ts.net/api/health` from a phone on mobile data. The app log
   shows the phone's public IP as the client address, not `172.x`.
5. Proxy: `EVERTOLD_INGRESS=proxy` + Caddy on the host. `ss -ltnp | grep 8081` shows
   `127.0.0.1:8081` only.
