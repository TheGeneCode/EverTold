# Plan: Tailscale Funnel and own-reverse-proxy ingress overlays

## Phase Context
Phase 2 of 3. Strategy: `plans/tailscale-proxy-ingress-options/strategy-tailscale-proxy-ingress-options.md`.
Phase 1 made `docker-compose.prod.yml` ingress-agnostic. It forces `EVERTOLD_TRUSTED_PROXY=off`
and has no ingress service. It moved Cloudflare into `docker-compose.cloudflare.yml` and added
`scripts/prod-compose-args.sh` (`INGRESSES="cloudflare"`), which every recipe/script uses. It
also added `backend/tests/compose_support.py`, `test_ops_compose_ingress.py` and `test_prod_compose_args.py`.
This phase adds `docker-compose.tailscale.yml` + `ops/tailscale/serve.json` and
`docker-compose.proxy.yml`, and registers both with the resolver.
Run after `tailscale-proxy-ingress-options-phase-01.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes from its checkpoint.

## Context
Cloudflare needs a domain (~$10/yr) with its DNS on Cloudflare, which is a real barrier for a
second family. Tailscale Funnel gives free public HTTPS on `https://<name>.<tailnet>.ts.net` with
no domain and no DNS change. Families that already run Caddy/nginx/Traefik want the production
hardening and backups without the tunnel. After this phase both are one `.env` setting away.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Overlay shape to copy (forced env + sidecar with pin, limits, logging, healthy wait) | `docker-compose.cloudflare.yml` |
| Resolver list | `scripts/prod-compose-args.sh` `INGRESSES=` |
| Per-overlay create check (already loops `--list`; stub is generated from `config --services`) | `scripts/prod-profile-check.sh` |
| Compose test helpers | `from compose_support import BACKUP_VARS, REPO_ROOT, prod_with, run_compose, write_env` |
| Overlay ↔ resolver consistency test (goes green only when both files + list entries exist) | `backend/tests/test_ops_compose_ingress.py` `test_every_selectable_ingress_has_an_overlay_file_and_back` |
| Trust modes | `backend/src/evertold/config.py` `ProxyTrust` (`off`/`cloudflare`/`forwarded`), `trusted_proxy_hops` (1–5) |

Verified facts (planning session, do not re-research):
- Image pin, resolved 2026-12-19 (newest release; the `stable` tag lags):
  `tailscale/tailscale:v1.106.6@sha256:b6f00ab1c0a8423591e587847c58ac21f64c043fc644a161a7f85791dbd94f45`.
- `TS_SERVE_CONFIG` takes a JSON file. Mount its **directory**, not the file, or config updates
  are missed. containerboot substitutes the literal `${TS_CERT_DOMAIN}` inside it.
- `TS_USERSPACE` defaults to true (no `cap_add`, no `/dev/net/tun`). `TS_AUTH_ONCE` defaults to
  false, which re-logs in on every start and breaks once the auth key expires. Set it `true`.
- Serve's proxy (`ipn/ipnlocal/serve.go` `addProxyForwardedHeaders`) **sets**, not appends,
  `X-Forwarded-For` to the caller's address. So exactly one trusted hop is correct and a
  caller-sent chain never survives.

## Approach
Two overlays shaped exactly like `docker-compose.cloudflare.yml`. Each forces the trust mode its
edge can vouch for, over `prod.yml`'s fail-safe `off`. Tailscale also forces hops to `1`
(fixed topology). The proxy overlay leaves hops to `.env`, because a CDN in front of your proxy
makes it `2`. The proxy overlay publishes on `127.0.0.1` with no variable for the host address:
that address is the safety invariant, only the port number is configurable. Tailscale
state lives in a gitignored `./tailscale-state` bind mount, outside `./data`, so the node key
never lands in restic snapshots. Rejected: kernel-mode Tailscale (needs capabilities a NAS may
refuse), and `network_mode: service:tailscale` on `app` (it would rewrite the base service's
networking for every ingress).

## Implementation Steps
**Model profile:** 0 opus · 5 sonnet · 0 haiku

### Step 1 — Tailscale overlay and serve config
**Model:** sonnet — full content given; tests in step 4 pin it.

New `ops/tailscale/serve.json`:
```json
{
  "TCP": { "443": { "HTTPS": true } },
  "Web": {
    "${TS_CERT_DOMAIN}:443": { "Handlers": { "/": { "Proxy": "http://app:8000" } } }
  },
  "AllowFunnel": { "${TS_CERT_DOMAIN}:443": true }
}
```

New `docker-compose.tailscale.yml`:
```yaml
# Tailscale Funnel ingress: EVERTOLD_INGRESS=tailscale. Layered on docker-compose.yml +
# docker-compose.prod.yml by scripts/prod-compose-args.sh. Setup: docs/ops/DEPLOY.md.
#
# Free public HTTPS on https://<TAILSCALE_HOSTNAME>.<your-tailnet>.ts.net with no domain and no
# DNS change. Like the tunnel, tailscaled dials out, so no port is published and
# EVERTOLD_COOKIE_SECURE stays 1. Funnel's free tier is bandwidth-limited and meant for personal
# use: fine for a family journal, not for a public site.
services:
  app:
    environment:
      # Tailscale Serve replaces X-Forwarded-For with the caller's own address (one entry), so
      # the rightmost hop is the real client and a forged chain never survives. Forced, like
      # cloudflare: environment outranks env_file. Overrides prod.yml's fail-safe `off`.
      - EVERTOLD_TRUSTED_PROXY=forwarded
      - EVERTOLD_TRUSTED_PROXY_HOPS=1

  tailscale:
    image: tailscale/tailscale:v1.106.6@sha256:b6f00ab1c0a8423591e587847c58ac21f64c043fc644a161a7f85791dbd94f45
    # Pinned, not :latest — an unattended pull must never swap the ingress out from under a
    # working Funnel. Bump deliberately, see docs/ops/UPDATE.md.
    environment:
      - TS_AUTHKEY=${TAILSCALE_AUTHKEY:?set TAILSCALE_AUTHKEY in .env}
      - TS_HOSTNAME=${TAILSCALE_HOSTNAME:-evertold}
      # Log in only when ./tailscale-state holds no login. The default re-logs in on every
      # start, which fails once the auth key has expired (90 days at most).
      - TS_AUTH_ONCE=true
      - TS_STATE_DIR=/var/lib/tailscale
      # Userspace networking needs no cap_add or /dev/net/tun, which a NAS may refuse.
      - TS_USERSPACE=true
      # Keep Docker's resolver so the serve config's http://app:8000 still resolves.
      - TS_ACCEPT_DNS=false
      - TS_SERVE_CONFIG=/config/serve.json
    volumes:
      # The node's login and private key. Outside ./data on purpose: it stays out of the
      # restic snapshots, and losing it only means logging in again (docs/ops/VPS-MIGRATION.md).
      - ./tailscale-state:/var/lib/tailscale
      # A directory, not the file: Tailscale only notices serve-config changes on a directory mount.
      - ./ops/tailscale:/config:ro
    depends_on:
      app:
        # Same reason as cloudflared: don't advertise a hostname while the app is still migrating.
        condition: service_healthy
    restart: always
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
    cpu_shares: 256
    deploy:
      resources:
        limits:
          # tailscaled with userspace networking sits well under this at family scale.
          memory: 256m
```
`.gitignore`: add `/tailscale-state/` beside the existing `data/` entry (l.21), with a comment line
above it: `# Tailscale node login + private key (docker-compose.tailscale.yml)`.

### Step 2 — Own-reverse-proxy overlay
**Model:** sonnet — small, fully specified.

New `docker-compose.proxy.yml`:
```yaml
# Your own HTTPS reverse proxy (Caddy, nginx, Traefik) on this host: EVERTOLD_INGRESS=proxy.
# Layered on docker-compose.yml + docker-compose.prod.yml by scripts/prod-compose-args.sh.
# Setup: docs/ops/DEPLOY.md. Point the proxy at http://127.0.0.1:${EVERTOLD_PROXY_PORT:-8081}.
#
# EVERTOLD_COOKIE_SECURE stays forced to 1 (prod.yml): the proxy must terminate HTTPS.
services:
  app:
    ports:
      # Loopback only, and deliberately not configurable: `forwarded` believes X-Forwarded-For,
      # so anything that reached this port without passing through your proxy could forge its
      # address past every rate limit (docs/ops/HARDENING.md). Only the port number varies.
      - "127.0.0.1:${EVERTOLD_PROXY_PORT:-8081}:8000"
    environment:
      # Overrides prod.yml's fail-safe `off`. EVERTOLD_TRUSTED_PROXY_HOPS is NOT forced: it is
      # the number of proxies you run (1, or 2 with a CDN in front of yours) and comes from .env.
      - EVERTOLD_TRUSTED_PROXY=forwarded
```

### Step 3 — Register both with the resolver and the create check
**Model:** sonnet — two one-line edits plus a scratch-env line.

- `scripts/prod-compose-args.sh`: `INGRESSES="cloudflare tailscale proxy"`.
- `scripts/prod-profile-check.sh`: add `TAILSCALE_AUTHKEY=prod-profile-check` to the scratch env
  heredoc. The loop and stub generation already cover the new overlays. Confirm by reading
  `check_ingress`: the proxy overlay's `ports:` is only bound on start, so `create` is safe.
- `.env.example`: in the `# --- Production ---` section, replace the phase-1 comment
  above `EVERTOLD_INGRESS=cloudflare` with:
  ```
  # How the family reaches the server: cloudflare (Cloudflare Tunnel; needs your own domain),
  # tailscale (Tailscale Funnel; free https://<name>.<tailnet>.ts.net address, no domain) or
  # proxy (your own HTTPS reverse proxy on this machine). Read by scripts/prod-compose-args.sh,
  # not by the app. Setup for each: docs/ops/DEPLOY.md.
  ```
  After `CLOUDFLARE_TUNNEL_TOKEN=` add (comments above keys, never inline):
  ```
  # EVERTOLD_INGRESS=tailscale only: an auth key from the Tailscale admin console
  # (Settings > Keys). Used for the first login; the login is then kept in ./tailscale-state.
  TAILSCALE_AUTHKEY=
  # EVERTOLD_INGRESS=tailscale only: the machine name, which becomes the start of the address
  # https://<name>.<your-tailnet>.ts.net (set EVERTOLD_PUBLIC_BASE_URL to that address).
  TAILSCALE_HOSTNAME=evertold
  # EVERTOLD_INGRESS=proxy only: the port the app listens on at 127.0.0.1 for your proxy.
  EVERTOLD_PROXY_PORT=8081
  ```

### Step 4 — Tests
**Model:** sonnet — Tests table is the spec; helpers exist.

Append tests 1–11 to `backend/tests/test_ops_compose_ingress.py`. Build env files with
`write_env(tmp_path / "x.env", {**BACKUP_VARS, ...})` and file args with `prod_with("tailscale")` /
`prod_with("proxy")`. Use `config --format json` and `json.loads`. Add tests 12–13 to
`backend/tests/test_prod_compose_args.py`. `test_every_selectable_ingress_has_an_overlay_file_and_back`
must now see `{"cloudflare", "tailscale", "proxy"}` with no edit. `test_prod_sidecar_images_are_digest_pinned`
now covers the Tailscale image automatically.

Required-var parity: `docker compose config` reports missing `:?` vars in file-declaration order
(documented at `test_ops_compose.py` "_OTHER_REQUIRED_VARS"). Always set `BACKUP_VARS`, so the
Tailscale guard is the one that fires.

### Step 5 — CONFIGURATION.md rows
**Model:** sonnet — doc rows held by `test_config_docs.py`.

`docs/CONFIGURATION.md` § Deploy and compose: update the `EVERTOLD_INGRESS` meaning to list
`cloudflare` | `tailscale` | `proxy`. Add three rows, keeping the table's alphabetical order:
- `EVERTOLD_PROXY_PORT` | optional | `8081` | Compose-only, `EVERTOLD_INGRESS=proxy`. Port the app is published on at `127.0.0.1` (never another address) for your reverse proxy to forward to.
- `TAILSCALE_AUTHKEY` | required (tailscale) | — | Tailscale auth key for the first login of the `tailscale` container; the login is then kept in `./tailscale-state`. The Tailscale overlay refuses to start without it.
- `TAILSCALE_HOSTNAME` | optional | `evertold` | Tailnet machine name; the public address becomes `https://<name>.<tailnet>.ts.net`. Set `EVERTOLD_PUBLIC_BASE_URL` to match.

## Tests
Shared helpers: `backend/tests/compose_support.py`, `backend/tests/script_support.py`.

| # | Test name | Setup | Expected |
|---|---|---|---|
| 1 | `test_tailscale_overlay_requires_authkey` | `prod_with("tailscale")`, `BACKUP_VARS` only, `config -q` | rc ≠ 0; stderr has `set TAILSCALE_AUTHKEY in .env` |
| 2 | `test_tailscale_authkey_empty_string_fails_same_as_unset` | `TAILSCALE_AUTHKEY=` | same as 1 |
| 3 | `test_tailscale_overlay_forces_forwarded_one_hop` | key set, env file adds `EVERTOLD_TRUSTED_PROXY=cloudflare`, `EVERTOLD_TRUSTED_PROXY_HOPS=3` | app env `forwarded`, hops `"1"` |
| 4 | `test_tailscale_overlay_publishes_no_port_and_has_no_cloudflared` | key set | `app` and `tailscale` have no `ports`; no `cloudflared` service |
| 5 | `test_tailscale_mounts_state_and_serve_config_dir_read_only` | key set | volume target `/config`: `read_only` true, `Path(source).name == "tailscale"`; target `/var/lib/tailscale`: `Path(source).name == "tailscale-state"` |
| 6 | `test_tailscale_auth_once_and_hostname_default_and_override` | key set; then `TAILSCALE_HOSTNAME=grandma` | `TS_AUTH_ONCE == "true"`; `TS_HOSTNAME` `evertold` then `grandma` |
| 7 | `test_tailscale_waits_for_app_healthy` | key set | `depends_on.app.condition == "service_healthy"` |
| 8 | `test_serve_config_proxies_root_to_app_and_allows_funnel` | `json.loads(ops/tailscale/serve.json)` (no compose) | `TCP["443"]["HTTPS"] is True`; `Web["${TS_CERT_DOMAIN}:443"]["Handlers"]["/"]["Proxy"] == "http://app:8000"`; `AllowFunnel` same key `is True` |
| 9 | `test_proxy_overlay_publishes_loopback_only_and_honours_port` | `prod_with("proxy")`, `BACKUP_VARS`; then add `EVERTOLD_PROXY_PORT=9443` | published `"8081"` then `"9443"`; `host_ip == "127.0.0.1"` both times; exactly one port entry |
| 10 | `test_proxy_overlay_forces_forwarded_and_leaves_hops_alone` | yaml-load `docker-compose.proxy.yml` directly + compose run with `EVERTOLD_TRUSTED_PROXY=cloudflare` | rendered `forwarded`; overlay file's `app.environment` has no `EVERTOLD_TRUSTED_PROXY_HOPS` entry |
| 11 | `test_proxy_overlay_needs_no_ingress_secret_and_runs_no_sidecar` | `BACKUP_VARS` only | rc 0; services exactly `{app, litestream, backup}` |
| 12 | `test_accepts_tailscale_and_proxy` (parametrized) | `.env` `EVERTOLD_INGRESS=<name>` | stdout ends `docker-compose.<name>.yml` |
| 13 | `test_list_prints_every_ingress` | `--list` | lines exactly `cloudflare`, `tailscale`, `proxy` |

## Verification
- `just check-fast`
- `just test-api-ops` (touches `docker-compose*.yml`, `scripts/`, `ops/`)
- `bash scripts/prod-profile-check.sh`: needs the Docker daemon; must pass for all three overlays
- Live smoke (human, needs a Tailscale account; not part of the phase's automated gate). On a
  scratch checkout, never the family server: in the admin console, enable MagicDNS + HTTPS
  certificates and Funnel. Create an auth key. Set `EVERTOLD_INGRESS=tailscale`,
  `TAILSCALE_AUTHKEY`, the backup vars, and `EVERTOLD_PUBLIC_BASE_URL=https://evertold.<tailnet>.ts.net`.
  Run `docker compose $(bash scripts/prod-compose-args.sh) up -d --build`. Expect:
  `docker compose $(bash scripts/prod-compose-args.sh) logs tailscale` shows the node up and serving.
  From a phone on mobile data, `https://evertold.<tailnet>.ts.net/api/health` returns OK.
  The client address the app resolves for a phone request must be the **phone's public IP**. Find
  the log line that carries it (`backend/src/evertold/auth/ratelimit.py` `client_ip()` callers;
  docs/ops/HARDENING.md § Logging). If none logs it at default level, five wrong claim codes from
  the phone should trip the per-client limit for the phone alone, not for a second device. A
  `172.x` address or a shared bucket means `forwarded` is not seeing Serve's header: stop and
  investigate before phase 3. If `app` does not resolve from the tailscale container (502 at the Funnel URL), record
  that and change the serve target before continuing.
