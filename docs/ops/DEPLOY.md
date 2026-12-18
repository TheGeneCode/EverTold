# Running Evertold for your family

**Who this is for:** whoever looks after the family's tech, installing Evertold on a machine that stays on.

**You need:** an always-on Linux machine with Docker Engine and Compose v2 (a NAS that runs Docker, a mini-PC, or a small VPS), a domain (about $10/year), a free Cloudflare account, and a second disk or machine for backups. `just` is optional: every step shows the plain `docker compose` command.

**Time:** 1–2 hours, plus up to a day waiting for DNS.

Tried it on your own computer first? That is [QUICKSTART.md](../QUICKSTART.md). This page is the real install, written for someone who will not remember any of it in six months. Follow it top to bottom.

## 1. What you're building

Evertold runs as a single `app` container plus a `cloudflared` sidecar on your server.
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

**Production** (your always-on server) is a separate, tunnel-only compose
profile: `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d` (or
`just prod-up`) adds `cloudflared` (the sole ingress — no port is published), `litestream`
(continuous SQLite replication to a second disk), and `backup` (nightly encrypted restic
snapshots to somewhere other than this server). Full first-time setup is the rest of this
guide. The two backup sidecars — what they protect against, the one-time desktop `rest-server`
setup, retention policy, and the status-JSON contract the Steward screen reads — are in
[`BACKUPS.md`](BACKUPS.md). The optional voice-transcription worker
(`COMPOSE_PROFILES=transcribe`, or a desktop GPU run) is covered in
[`docs/ops/TRANSCRIPTION.md`](TRANSCRIPTION.md).

Every deploy variable is documented in [docs/CONFIGURATION.md](../CONFIGURATION.md#deploy-and-compose).

## 2. Pick a home for it: `$EVERTOLD_HOME`

Choose one folder for everything Evertold keeps on this machine, and use it in every command
below. `/opt/evertold` is a fine choice on most Linux servers. Avoid spaces in the path: the scheduled updater writes it into a crontab line unquoted.

```bash
export EVERTOLD_HOME=/opt/evertold
sudo mkdir -p "$EVERTOLD_HOME" && sudo chown "$USER" "$EVERTOLD_HOME"
git clone https://github.com/TheGeneCode/EverTold.git "$EVERTOLD_HOME/repo"
cd "$EVERTOLD_HOME/repo"
```

```
$EVERTOLD_HOME/
├── repo/                  the code (your clone)
│   ├── .env               your settings and secrets (step 6)
│   └── data/              the database and every attachment: your family's memories
├── update.log             written by the optional scheduled updater
├── deploy-status.json     outcome of the last automatic update
└── .deployed_commit       which commit the running images were built from
```

Docker must be installed first: <https://docs.docker.com/engine/install/>. On a Synology NAS,
see [Example: Synology DSM](#example-synology-dsm).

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
3. Name it `evertold`.
4. Cloudflare shows you a connector token. **Copy it.**
5. On your server, paste it into `CLOUDFLARE_TUNNEL_TOKEN` in `.env` (step 6).

**This token is the entire ingress.** Anyone with it can stand up a connector that answers
for your hostname. Never commit it — `.env` is already gitignored — and never paste it
anywhere but your server's `.env` file.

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

## 6. Fill in `.env`

```bash
cd "$EVERTOLD_HOME/repo"
cp .env.example .env
chmod 600 .env
```

Then edit `.env` and set:

```
EVERTOLD_PUBLIC_BASE_URL=https://<your-hostname>
EVERTOLD_COOKIE_SECURE=1
CLOUDFLARE_TUNNEL_TOKEN=<the token from step 4>
```

`EVERTOLD_PUBLIC_BASE_URL` must match the hostname you routed in step 5, scheme included —
claim links, QR codes, and every emailed link are built from this value. Also fill in the
SMTP block in `.env.example` if you want outbound email (weekly digests, invites); see the
comments there for each key.

### The two backup settings the production stack will not start without

`docker-compose.prod.yml` also runs the backups, and refuses to start until both are set.

- **`LITESTREAM_REPLICA_PATH`** — a folder on a **different physical disk** from the one
  holding `data/`. Create it first (for example `sudo mkdir -p /mnt/backup-disk/evertold`).
  If it does not exist, Docker creates it as an empty root-owned folder on whatever disk the
  path lands on, and the "second copy" quietly lives next to the first.
- **`RESTIC_PASSWORD_FILE`** — a file holding the password that encrypts your snapshots:

  ```bash
  mkdir -p secrets
  openssl rand -base64 32 > secrets/restic-password
  chmod 600 secrets/restic-password
  ```

  Keep a copy of that password **off this machine** (a password manager). Without it no
  snapshot can ever be read. If the file is missing when the stack starts, Docker mounts an
  empty directory in its place and the backups fail.

`RESTIC_REPOSITORY` (where the snapshots go) is covered in [BACKUPS.md](BACKUPS.md).

## 7. First boot

From `$EVERTOLD_HOME/repo`:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

(Shorthand with `just`: `just prod-up`.) Then check the containers are healthy:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
```

Both `app` and `cloudflared` should show as healthy/running. Then confirm the public path
works:

```bash
curl -fsS https://<your-hostname>/api/health
```

Finally open `https://<your-hostname>/setup`. It asks for a **setup code**; read it from:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml logs app | grep -i "setup code"
```

or set `EVERTOLD_SETUP_CODE` yourself. See
[HARDENING.md § First-run setup](HARDENING.md#first-run-setup).

## 8. Check nothing is exposed on your network

From another device on the same LAN (not the server itself):

```bash
curl http://<server-lan-ip>:8081/api/health
```

This **must fail** (connection refused). If it succeeds, something ran a bare
`docker compose up` on the server, which auto-merges `docker-compose.override.yml` and
publishes port 8081. Fix it with:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml down
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

(Shorthand: `just prod-down && just prod-up`.)

## 9. Set up backups before you invite anyone

**Your memories live in one SQLite file: `repo/data/evertold.db`, plus `repo/data/attachments/`.**
If this machine's disk dies and nothing else holds a copy, they are gone. Follow
[BACKUPS.md](BACKUPS.md) for the one-time `rest-server` setup, then run
[the restore drill](RESTORE-DRILL.md) at least once. Until that drill has passed, the backups
this stack is already taking are unverified artifacts, not a safety net.

## 10. Keep it updated

Updating is [UPDATE.md](UPDATE.md): by hand in about ten minutes, or on an optional schedule
so a push to `main` lands on its own.

## 11. Other ways in: your own reverse proxy, or Tailscale

If you would rather not use Cloudflare, you can put Caddy, nginx or Traefik with TLS in front of
the app, or use Tailscale (tailnet-only, or Serve/Funnel; see
[FUTURE-IDEAS.md](../FUTURE-IDEAS.md) item 21). Each needs its own values for
`EVERTOLD_COOKIE_SECURE`, `EVERTOLD_TRUSTED_PROXY` and `EVERTOLD_TRUSTED_PROXY_HOPS`, listed in
[HARDENING.md § Deployment shapes](HARDENING.md#deployment-shapes). The app's port must be
reachable **only from the proxy**: a trusting mode on an open port lets anyone forge their
address past the rate limits (see
[the contract](HARDENING.md#the-evertold_trusted_proxy-contract); the app fails closed on a
mismatch).

Plainly: `docker-compose.prod.yml` is built for the tunnel. It forces
`EVERTOLD_TRUSTED_PROXY=cloudflare`, requires the tunnel token, and is also the file that runs
the backups. Going without the tunnel today means writing your own compose override and running
the backups yourself. A ready-made file for that is a [FUTURE-IDEAS.md](../FUTURE-IDEAS.md)
item (Tailscale Funnel is item 21).

## 12. Troubleshooting

| Symptom | Likely cause |
|---|---|
| Hostname returns 502 | `app` container unhealthy, or the Public Hostname service URL is wrong (should be `app:8000`) |
| Tunnel shows "Down" in the Zero Trust dashboard | `CLOUDFLARE_TUNNEL_TOKEN` is missing, wrong, or was rotated |
| DNS resolves but the connection times out | Hostname exists in DNS but isn't routed to this tunnel — recheck step 5 |
| Claim links / QR codes point at `localhost` | `EVERTOLD_PUBLIC_BASE_URL` is unset or still the `.env.example` default |
| First boot fails immediately with a `CLOUDFLARE_TUNNEL_TOKEN`, `LITESTREAM_REPLICA_PATH` or `RESTIC_PASSWORD_FILE` error | Expected — `docker-compose.prod.yml` refuses to start without them rather than run without ingress or backups. Set them in `.env` (steps 4 and 6) |
| `permission denied … /var/run/docker.sock` | The account running the command cannot reach the Docker socket. Add it to the `docker` group (then log out and back in), or run with `sudo` |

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

## Example: Synology DSM

The maintainer runs this on a Synology NAS. Everything above applies; these are the differences.

- Use `EVERTOLD_HOME=/volume1/docker/evertold`. Container Manager (from Package Center)
  provides Docker.
- DSM's `/var/run/docker.sock` is root-only and DSM ships no `docker` group, so run the compose
  commands with `sudo`, or add the sudoers rule in
  [UPDATE.md](UPDATE.md#optional-push-to-nas-helper-scripts).
- `/volume1/docker` is readable by other accounts on the NAS, so the `chmod 600 .env` in step 6
  matters.
- Point `LITESTREAM_REPLICA_PATH` at a second volume, for example `/volume2/backup/evertold`.

### Synology troubleshooting

| Symptom | Likely cause |
|---|---|
| `permission denied … /var/run/docker.sock`, or `cannot reach the Docker daemon as <user>` in `update.log` | The account running `nas-update.sh` cannot reach DSM's root-only docker socket — run it as root or add the docker sudoers rule in [UPDATE.md](UPDATE.md#optional-push-to-nas-helper-scripts) |
| `Error response from daemon: NanoCPUs can not be set…` | A CPU *quota* (`cpus:`) has come back into `docker-compose.prod.yml`. DSM's kernel has no CFS bandwidth control, so any container carrying one fails to create. Use `cpu_shares` weights; `just prod-profile-check` catches this before a deploy |
| Hostname fails while every container shows "Up … (healthy)"; `cloudflared` logs `lookup app on 127.0.0.11:53: no such host` | Docker's embedded DNS lost the stack's service names. Seen 2026-10-06: `"live-restore": true` had been added to `/var/packages/ContainerManager/etc/dockerd.json`, dockerd restarted, and the containers survived it without their DNS records (Docker 24.0.2). The app's healthcheck probes `127.0.0.1`, so it stays healthy and `restart: always` never fires. Restore with `docker compose -f docker-compose.yml -f docker-compose.prod.yml restart`; keep `live-restore` **off** so a daemon restart stops the containers and `restart: always` brings them back with fresh DNS (backup of the bad config: `dockerd.json.bak-liverestore-20261008`) |
