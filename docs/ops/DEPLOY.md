# Deploying Evertold

This is a from-scratch, first-time deploy guide, written for someone who has never done
this before and will not remember any of it in six months. Follow it top to bottom.

## 1. What you're building

Evertold runs as a single `app` container plus a `cloudflared` sidecar on the family NAS.
Production is **tunnel-only**: the app never publishes a port to the LAN or the internet.
The only path in is the Cloudflare Tunnel.

```
browser → Cloudflare edge → tunnel → cloudflared container → app:8000
```

`cloudflared` holds an outbound connection to Cloudflare's edge — there is nothing to port-
forward on your router, and no inbound firewall rule to open.

### How the container serves the app

In production there is no Vite: FastAPI serves the built SPA itself. Point
`EVERTOLD_STATIC_DIR` at `frontend/build` and a catch-all route serves matching files,
falling back to `index.html` so client-side deep links work. `/api/*` always wins over the
fallback, so unknown API paths stay JSON 404s rather than returning the app shell.

One container serves everything. The multi-stage [`Dockerfile`](../../Dockerfile) builds the SPA on
Node and the backend venv in a builder stage (which alone has `git`, for git-sourced deps
like `genekit`), then copies both into a `uv`-managed Python image that serves the API and those
static files; [`docker-compose.yml`](../../docker-compose.yml) mounts `./data` for the SQLite
database and, under it, `data/attachments/` for uploaded photos and voice recordings — no
separate volume, so it rides the same restic snapshot with no extra ops step (Litestream does
not cover it; see [`BACKUPS.md`](BACKUPS.md)). On boot the entrypoint
applies Alembic migrations, then starts uvicorn.

For quick local testing (dev-shaped, publishes port `8081`, no tunnel):

```sh
cp .env.example .env      # then edit if the defaults don't suit
docker compose up -d --build
curl http://localhost:8081/api/health
```

`bash scripts/compose-smoke.sh` (or `just smoke`) does that end to end — build, start, poll
until healthy, assert `"journal_mode":"wal"`, tear down — and is the acceptance check for a
deploy.

**Production** (the family NAS, or a VPS unchanged) is a separate, tunnel-only compose
profile: `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d` (or
`just prod-up`) adds `cloudflared` (the sole ingress — no port is published), `litestream`
(continuous SQLite replication to a second volume), and `backup` (nightly encrypted restic
snapshots off the NAS). Full first-time setup is the rest of this guide. The two backup sidecars — what they protect
against, the one-time desktop `rest-server` setup, retention policy, and the status-JSON
contract phase 5's Steward screen reads — are in
[`BACKUPS.md`](BACKUPS.md). The optional voice-transcription worker
(`COMPOSE_PROFILES=transcribe`, or a desktop GPU run) is covered in
[`docs/ops/TRANSCRIPTION.md`](TRANSCRIPTION.md).

Every deploy variable is documented in [docs/CONFIGURATION.md](../CONFIGURATION.md#deploy-and-compose).

## 2. Prerequisites

- A domain you control (any registrar).
- A free Cloudflare account.
- Docker and the Compose plugin installed on the NAS.
- This repo cloned on the NAS at `/volume1/docker/evertold/repo`.

## 3. Put the domain on Cloudflare DNS

1. In the Cloudflare dashboard, **Add a site**, enter your domain, and pick the **Free**
   plan.
2. Cloudflare gives you two nameservers. Copy them.
3. At your domain's registrar, replace the existing nameservers with those two.
4. Wait for Cloudflare to show the site as **Active** — this can take minutes, or up to
   24 hours depending on the registrar's DNS propagation.

Cost note: Cloudflare's Free plan and the tunnel itself are $0. The only recurring cost is
the domain registration, typically ~$10/year.

## 4. Create the tunnel

1. In the Cloudflare **Zero Trust** dashboard, go to **Networks → Tunnels → Create a
   tunnel**.
2. Choose connector type **Cloudflared**.
3. Name it `evertold-nas`.
4. Cloudflare shows you a connector token. **Copy it.**
5. On the NAS, paste it into `CLOUDFLARE_TUNNEL_TOKEN` in `.env`.

**This token is the entire ingress.** Anyone with it can stand up a connector that answers
for your hostname. Never commit it — `.env` is already gitignored — and never paste it
anywhere but the NAS's `.env` file.

## 5. Route the hostname

Still in the tunnel you just created, open the **Public Hostname** tab and add a route:

- **Subdomain + domain**: whatever hostname you want the family to use (e.g.
  `family.example.com`).
- **Service type**: `HTTP`.
- **URL**: `app:8000`.

**Why `app:8000` and not `localhost:8000`**: `cloudflared` and `app` share the Docker
Compose network, so `app` is the service's DNS name on that network. `localhost` inside the
`cloudflared` container refers to `cloudflared` itself, which has nothing listening on
port 8000 — this is the single most common way a fresh tunnel setup breaks.

## 6. Set the rest of `.env`

On the NAS, in `.env`, set:

```
EVERTOLD_PUBLIC_BASE_URL=https://<your-hostname>
EVERTOLD_COOKIE_SECURE=1
```

`EVERTOLD_PUBLIC_BASE_URL` must match the hostname you routed in step 5, scheme included —
claim links, QR codes, and every emailed link are built from this value. Also fill in the
SMTP block in `.env.example` if you want outbound email (weekly digests, invites); see the
comments there for each key.

## 7. First boot

From the repo root on the NAS:

```bash
just prod-up
```

Then check both containers are healthy:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
```

Both `app` and `cloudflared` should show as healthy/running. Then confirm the public path
works:

```bash
curl -fsS https://<your-hostname>/api/health
```

Finally open `https://<your-hostname>/setup`. It asks for a **setup code**: read it from
`docker compose -f docker-compose.yml -f docker-compose.prod.yml logs app` (the line that
says `Setup code:`), or set `EVERTOLD_SETUP_CODE` yourself. See
[HARDENING.md § First-run setup](HARDENING.md#first-run-setup).

## 8. Verify tunnel-only

From another device on the same LAN (not the NAS itself):

```bash
curl http://<nas-lan-ip>:8081/api/health
```

This **must fail** (connection refused). If it succeeds, something ran a bare
`docker compose up` on the NAS, which auto-merges `docker-compose.override.yml` and
publishes port 8081. Fix it with:

```bash
just prod-down && just prod-up
```

## 9. Set up backups

Before any real family data lives here: follow [BACKUPS.md](BACKUPS.md) for the one-time
desktop `rest-server` setup, then run [the restore drill](RESTORE-DRILL.md) at least once.
Until that drill has passed, the backups this stack is already taking are unverified
artifacts, not a safety net.

## 11. Put the updater on a schedule

1. Confirm the deploy clone can fetch unattended: `cd /volume1/docker/evertold/repo && git fetch origin`
   must succeed with no prompt. A private repo needs a deploy key at `~/.ssh/id_ed25519` for
   the user the schedule runs as (root), with the public half added to the repo's Deploy Keys.
2. Install: `sudo sh scripts/nas-install-schedule.sh --dry-run` to read the block, then without
   `--dry-run` to install it.
3. Verify: wait one interval, then `tail /volume1/docker/evertold/update.log` — expect a
   `=== auto-update finished (no-op) ===` line. `cannot reach the Docker daemon as <user>`
   there means the entry runs as an account that cannot reach DSM's root-only docker socket:
   either run it as root, or give that account the sudoers rule in
   [UPDATE.md](UPDATE.md#push-button-from-the-dev-box).
4. The DSM Task Scheduler alternative, in the same two lines the script prints. Note that a DSM
   major-version upgrade can rewrite `/etc/crontab`; if updates silently stop, re-run the
   installer or switch to Task Scheduler.
5. Optional alerting: set `DEPLOY_ALERT_URL` in the schedule's environment to have failures POST
   to a webhook. Unset means the feature is off, not broken.

## 12. Troubleshooting

| Symptom | Likely cause |
|---|---|
| Hostname returns 502 | `app` container unhealthy, or the Public Hostname service URL is wrong (should be `app:8000`) |
| Tunnel shows "Down" in the Zero Trust dashboard | `CLOUDFLARE_TUNNEL_TOKEN` is missing, wrong, or was rotated |
| DNS resolves but the connection times out | Hostname exists in DNS but isn't routed to this tunnel — recheck step 5 |
| Claim links / QR codes point at `localhost` | `EVERTOLD_PUBLIC_BASE_URL` is unset or still the `.env.example` default |
| `docker compose up` at step 7 fails immediately with a `CLOUDFLARE_TUNNEL_TOKEN` error | Expected — `docker-compose.prod.yml` refuses to start without the token rather than crash-looping `cloudflared` |
| `permission denied … /var/run/docker.sock`, or `cannot reach the Docker daemon as <user>` in `update.log` | The account running `nas-update.sh` cannot reach DSM's root-only docker socket — run it as root (step 11) or add the docker sudoers rule in [UPDATE.md](UPDATE.md#push-button-from-the-dev-box) |
| `Error response from daemon: NanoCPUs can not be set…` | A CPU *quota* (`cpus:`) has come back into `docker-compose.prod.yml`. DSM's kernel has no CFS bandwidth control, so any container carrying one fails to create. Use `cpu_shares` weights; `just prod-profile-check` catches this before a deploy |
| Hostname fails while every container shows "Up … (healthy)"; `cloudflared` logs `lookup app on 127.0.0.11:53: no such host` | Docker's embedded DNS lost the stack's service names. Seen 2026-10-06: `"live-restore": true` had been added to `/var/packages/ContainerManager/etc/dockerd.json`, dockerd restarted, and the containers survived it without their DNS records (Docker 24.0.2). The app's healthcheck probes `127.0.0.1`, so it stays healthy and `restart: always` never fires. Restore with `docker compose -f docker-compose.yml -f docker-compose.prod.yml restart`; keep `live-restore` **off** so a daemon restart stops the containers and `restart: always` brings them back with fresh DNS (backup of the bad config: `dockerd.json.bak-liverestore-20261008`) |

## 13. Deliberately not doing: Cloudflare Access on family paths

Cloudflare Access (an extra login screen at the edge, before the app) was considered and
rejected for the family-facing routes. A Journaler or Viewer is often an elder on a device
they rarely touch; a second login on top of Evertold's own session breaks the "no session
expiry, no unexpected auth prompts" invariant in `docs/UX-PRINCIPLES.md` §15. Requiring
Access here would mean an elder locked out of their own memories by an unfamiliar login
page they can't complete alone.

Access on `/admin` only remains an option worth revisiting: the Steward is tech-comfortable
by definition and already types a password to reach that screen, so a second gate there
doesn't create the same failure mode.
