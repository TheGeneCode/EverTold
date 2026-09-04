# Plan: Ops, backups & NAS deployment — Phase 1: Production compose & tunnel

## Phase Context

Phase 1 of 7. Nothing prior — this phase establishes the compose layout every later phase
adds services to.
This phase splits the single `docker-compose.yml` into base / dev-override / prod files,
turns the commented-out `cloudflared` stub into a real tunnel-only production profile with
healthchecks, restart policies, resource limits and Docker-level log rotation, and writes
the two runbooks (`DEPLOY.md`, `VPS-MIGRATION.md`) that make the whole thing repeatable.
Run this first. Sized for one `/implement-plan` session; if a limit interrupts the run, just
re-run `/implement-plan` — it resumes from its checkpoint file.

Stack decisions and the full architecture tree live in
`plans/ops-backups-deploy/strategy-ops-backups-deploy.md`. Do not restate them.

## Context

`docker-compose.yml` today is a single `app` service that publishes `8081:8000`, with a
commented-out `cloudflared` block. Production must be **tunnel-only** (no published port —
see the strategy index for the tradeoff), which Compose cannot express as an override
because `ports` lists merge additively. So the port has to move out of the base file and
into a dev-only file. Getting this shape right first is what lets phases 4 and 7 bolt on
sidecars without touching dev.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Current compose (app service, healthcheck, volumes) | `docker-compose.yml` |
| Container build (2-stage, `EVERTOLD_DATA_DIR=/data`, `EVERTOLD_STATIC_DIR=/app/static`) | `Dockerfile` |
| NAS auto-update entry point (runs `docker compose up -d`) | `scripts/nas-update.sh` |
| Compose smoke test (wait-for-health loop) | `scripts/compose-smoke.sh` |
| Recipe conventions (`set windows-shell`, one comment block per recipe) | `justfile` |
| Env documentation style (comment on the line **above** the key, never inline) | `.env.example` |
| Cookie/secure settings the prod profile must set | `backend/src/evertold/config.py` — `cookie_secure`, `public_base_url` |

## Approach

Three compose files. `docker-compose.yml` keeps the shared `app` service definition and
drops the `ports` block. `docker-compose.override.yml` is auto-merged by
`docker compose` with no flags and publishes `8081:8000`, so every existing dev workflow
(`just smoke`, local `docker compose up`) keeps working unchanged. `docker-compose.prod.yml`
is passed explicitly with `-f` (which suppresses the override) and adds `cloudflared`,
resource limits, and `logging` driver caps. `scripts/nas-update.sh` is updated to pass the
explicit `-f` pair so the NAS never accidentally picks up the dev override and publishes a
port to the LAN.

Resource limits target a low-end NAS (assume 4 GB RAM, 4 cores shared with other services):
`app` gets 1 GB / 1.5 CPU, `cloudflared` 128 MB / 0.25 CPU. Considered and rejected: a
single file driven by compose *profiles* — profiles can add services but cannot remove the
published port, which is the whole point.

## Implementation Steps

### Step 1 — Strip the published port out of the base compose file
**Model:** sonnet — a small, fully specified YAML edit with the smoke test as the backstop.

Modify `docker-compose.yml`. Remove the `ports:` block (and its two lines) and the entire
commented-out `cloudflared` stub at the bottom. Add a header comment explaining the
three-file layout. Final content:

```yaml
# Base stack: shared by dev and production.
#
# There is deliberately NO `ports:` here. Compose merges `ports` lists additively, so a
# published port in this file could never be removed by an override — and production is
# tunnel-only. The dev port lives in docker-compose.override.yml (auto-merged when you run
# a bare `docker compose`), and production is brought up with an explicit
#   -f docker-compose.yml -f docker-compose.prod.yml
# which suppresses the override entirely.
services:
  app:
    build: .
    volumes:
      # Must stay in sync with EVERTOLD_DATA_DIR: anything the app writes outside
      # this mount lives in the container's ephemeral layer and is lost on recreate.
      - ./data:/data
    env_file:
      - .env
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')"]
      interval: 30s
      timeout: 5s
      retries: 3
      start_period: 30s
```

`start_period: 30s` is new: the entrypoint runs migrations before uvicorn binds, and from
phase 6 it also takes a pre-migration backup, so a cold start can legitimately exceed
`interval * retries` and would otherwise be marked unhealthy on first boot.

### Step 2 — Add the dev override
**Model:** haiku — a new 12-line file, fully specified, verified by `just smoke`.

Create `docker-compose.override.yml`:

```yaml
# Development only. Compose auto-merges this file into docker-compose.yml whenever you run
# a bare `docker compose ...`, so `just smoke` and local `docker compose up` keep reaching
# the app on http://localhost:8081.
#
# Production explicitly passes `-f docker-compose.yml -f docker-compose.prod.yml`, and
# naming any file with -f suppresses this override — that is what keeps the NAS tunnel-only.
services:
  app:
    ports:
      - "8081:8000"
```

### Step 3 — Write the production compose profile
**Model:** opus — resource limits, log rotation, and the cloudflared dependency contract are the parts that fail quietly on a NAS.

Create `docker-compose.prod.yml`:

```yaml
# Production profile for the family NAS (and, unchanged, for a VPS — see
# docs/ops/VPS-MIGRATION.md). Bring it up with:
#   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
# or `just prod-up`.
#
# Tunnel-only by construction: naming files with -f suppresses docker-compose.override.yml,
# so no port is published to the LAN and the only ingress is the Cloudflare Tunnel. That is
# what lets EVERTOLD_COOKIE_SECURE stay 1 — there is no plain-http path an elder can land on.
services:
  app:
    # Docker's default json-file driver grows without bound; on a NAS that is how a disk
    # fills up months later. The app's own rotating file log (phase 3) is separate and
    # lives on the data volume.
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "5"
    deploy:
      resources:
        limits:
          # Sized for a 4 GB NAS shared with other services. uvicorn + APScheduler +
          # SQLite at family scale sits well under 300 MB; the headroom is for an export
          # or import archive being built in memory.
          memory: 1g
          cpus: "1.5"
        reservations:
          memory: 256m

  cloudflared:
    image: cloudflare/cloudflared:2025.11.1
    # Pinned, not :latest — an unattended `docker compose pull` on the NAS must never
    # swap the ingress out from under a working tunnel. Bump deliberately, see
    # docs/ops/UPDATE.md.
    command: tunnel --no-autoupdate run
    environment:
      - TUNNEL_TOKEN=${CLOUDFLARE_TUNNEL_TOKEN:?set CLOUDFLARE_TUNNEL_TOKEN in .env}
    depends_on:
      app:
        # Wait for the app's healthcheck, not just its start: cloudflared marks the tunnel
        # healthy the moment it connects, so starting it against an app still running
        # migrations advertises a hostname that 502s.
        condition: service_healthy
    restart: unless-stopped
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
    deploy:
      resources:
        limits:
          memory: 128m
          cpus: "0.25"
```

The `${VAR:?message}` form is load-bearing: it makes `docker compose up` fail loudly at
parse time with that message when the token is missing, instead of starting a cloudflared
that crash-loops.

### Step 4 — Point the NAS updater and smoke test at explicit files
**Model:** sonnet — small edits, but the failure mode (NAS silently publishing 8081) matters.

Modify `scripts/nas-update.sh`. Add near the top, after `REPO_DIR`:

```bash
# Explicit -f pair. A bare `docker compose` would auto-merge docker-compose.override.yml
# and publish port 8081 on the NAS's LAN address, quietly undoing tunnel-only.
COMPOSE="docker compose -f docker-compose.yml -f docker-compose.prod.yml"
```

Replace both `docker compose up -d` invocations (the no-op branch and the rebuild branch)
with `$COMPOSE up -d` and `$COMPOSE up -d --build` respectively.

Modify `scripts/compose-smoke.sh`: no functional change needed (it wants the dev override),
but add a comment above `docker compose build` recording that this script deliberately uses
the dev override and therefore the published port, and that production is verified by
`scripts/restore-drill.sh` and the runbooks instead.

### Step 5 — Production env keys
**Model:** haiku — mechanical `.env.example` additions in the established style.

Append to `.env.example`, keeping the house rule that the comment goes on the line *above*
the key (never inline — dotenv parsers swallow ` # ...` into the value):

```
# --- Production (tunnel-only) -------------------------------------------------
# Cloudflare Tunnel token from the Zero Trust dashboard (Networks > Tunnels > your tunnel >
# Install and run a connector). Treat it like a password: it is the whole ingress.
# Required by docker-compose.prod.yml; compose refuses to start without it.
CLOUDFLARE_TUNNEL_TOKEN=

# The public hostname the tunnel serves, with scheme. Claim links, QR codes and every email
# link are built from this, so a wrong value produces links nobody can open.
EVERTOLD_PUBLIC_BASE_URL=https://evertold.example.com

# Never 0 in production. The tunnel is always https, so the session cookie must be Secure.
# The only supported 0 is plain-http local development (`just dev-api-lan`).
EVERTOLD_COOKIE_SECURE=1
```

### Step 6 — Just recipes for the production stack
**Model:** haiku — four recipes following the existing comment-per-recipe convention.

Add to `justfile`, after the `smoke` recipe:

```just
# Bring up the production stack (app + cloudflared, tunnel-only). The explicit -f pair
# suppresses docker-compose.override.yml, which is what keeps port 8081 off the LAN.
prod-up:
    docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d

# Rebuild and restart the production stack. This is what scripts/nas-update.sh runs.
prod-rebuild:
    docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build

# Tail the production stack's logs.
prod-logs:
    docker compose -f docker-compose.yml -f docker-compose.prod.yml logs -f --tail 100

# Stop the production stack. Does not touch ./data.
prod-down:
    docker compose -f docker-compose.yml -f docker-compose.prod.yml down

# Validate that both compose profiles parse and resolve (catches a bad override or a
# missing required env var before it reaches the NAS). Runs in `just check`.
compose-check:
    docker compose config -q
    docker compose -f docker-compose.yml -f docker-compose.prod.yml config -q
```

Do **not** add `compose-check` to the `check` recipe in this phase — the Windows dev box has
Docker but `check` must stay runnable without it. Note that in the recipe comment and leave
`check` alone.

### Step 7 — The deploy runbook
**Model:** sonnet — long-form prose, no judgment calls, but it must be complete enough for future-you at 11pm.

Create `docs/ops/DEPLOY.md`. Write it for someone who has never done this before and will
not remember any of it in six months. Required sections, in order:

1. **What you're building** — one paragraph + the ingress diagram
   (`browser → Cloudflare edge → tunnel → cloudflared container → app:8000`).
2. **Prerequisites** — a domain, a free Cloudflare account, Docker + Compose on the NAS,
   the repo cloned to `/volume1/docker/evertold/repo`.
3. **Put the domain on Cloudflare DNS** — add site, pick Free plan, copy the two
   nameservers, change them at the registrar, wait for "Active" (minutes to 24h). Note the
   ~$10/yr registrar cost; Cloudflare's Free plan and the tunnel itself are $0.
4. **Create the tunnel** — Zero Trust dashboard → Networks → Tunnels → Create a tunnel →
   Cloudflared → name it `evertold-nas` → **copy the token** → paste into
   `CLOUDFLARE_TUNNEL_TOKEN` in `.env` on the NAS. Explicit warning that the token is the
   entire ingress and must never be committed (`.env` is already gitignored).
5. **Route the hostname** — in the tunnel's *Public Hostname* tab: subdomain + domain,
   Service type `HTTP`, URL `app:8000`. Explain **why `app:8000` and not `localhost`**: both
   containers share the compose network, so `app` is the service's DNS name; `localhost`
   inside `cloudflared` is cloudflared itself. This is the single most common failure.
6. **Set the rest of `.env`** — `EVERTOLD_PUBLIC_BASE_URL=https://<hostname>`,
   `EVERTOLD_COOKIE_SECURE=1`, plus a pointer to the SMTP block.
7. **First boot** — `just prod-up`, then
   `docker compose -f docker-compose.yml -f docker-compose.prod.yml ps` (expect both healthy)
   and `curl -fsS https://<hostname>/api/health`.
8. **Verify tunnel-only** — from another device on the LAN, `curl http://<nas-ip>:8081/api/health`
   must **fail**. If it succeeds, something ran a bare `docker compose up` and the dev
   override is live; fix with `just prod-down && just prod-up`.
9. **Troubleshooting table** — at minimum: 502 from the hostname (app unhealthy or wrong
   service URL); tunnel shows "Down" (bad/rotated token); DNS resolves but times out
   (hostname not routed); claim links point at localhost (`EVERTOLD_PUBLIC_BASE_URL` unset).
10. **Deliberately not doing: Cloudflare Access on family paths** — one paragraph recording
    the rejection (double login breaks elder UX per `docs/UX-PRINCIPLES.md` §15) and noting
    that Access on `/admin` only remains an option, since the Steward already types a
    password there.

### Step 8 — The VPS migration runbook
**Model:** sonnet — prose, but the ordering (stop before copy) is the part that must not be wrong.

Create `docs/ops/VPS-MIGRATION.md`, one page, numbered and boring. The premise: the same
compose stack, a restored `data/` volume, and a re-pointed tunnel — nothing is rebuilt from
scratch.

1. Provision the VPS, install Docker + Compose, clone the repo.
2. **Stop the NAS app first** — `just prod-down` on the NAS. Copying a live WAL-mode SQLite
   file is not a backup; this is why the app stops before anything is copied. (From phase 7
   the supported alternative is `scripts/restore-drill.sh --from restic` against the VPS,
   which needs no downtime — cross-reference it.)
3. Copy `data/` to the VPS (`rsync -av data/ vps:/srv/evertold/data/`) and copy `.env`
   separately, by hand, so no secret ends up in a shell-history one-liner.
4. `just prod-up` on the VPS. The tunnel will not be reachable yet — that is expected.
5. Re-point the tunnel: either move the same tunnel by installing the connector on the VPS
   with the same token (simplest — the hostname route is unchanged), or create a new tunnel
   and repoint the Public Hostname. Document the token-reuse path as the default and note
   that only one connector should run at a time to avoid split ingress.
6. Verify: `/api/health` over the public hostname, then sign in as Steward and open one
   entry. Then check `/admin/backups` (phase 5) and re-point the backup targets — the
   desktop `rest-server` is now reachable over the internet, not the LAN, so
   `RESTIC_REPOSITORY` must change or the off-site leg silently stops.
7. Decommission the NAS only **after** a green `scripts/restore-drill.sh` on the VPS.

## Tests

Compose and runbook changes have no unit-test surface; the verification is the compose
parser plus the existing smoke script.

| Test name | Setup | Expected result |
|---|---|---|
| `just compose-check` | Repo as committed, `.env` present with `CLOUDFLARE_TUNNEL_TOKEN` set to any non-empty value | Both invocations exit 0; neither prints a warning about an unset variable |
| `just compose-check` with the token unset | `CLOUDFLARE_TUNNEL_TOKEN=` removed from `.env` | The **prod** invocation exits non-zero with the message `set CLOUDFLARE_TUNNEL_TOKEN in .env`; the dev invocation still exits 0 |
| `docker compose config \| grep -c 8081` | Bare (dev) invocation | `1` — the dev override still publishes the port |
| `docker compose -f docker-compose.yml -f docker-compose.prod.yml config \| grep 8081` | Prod invocation | No match — **this is the tunnel-only assertion**, and the one that must never regress |
| `just smoke` | Docker host (NAS or WSL, not the Windows dev box) | `SMOKE OK` — proves the base+override pair is still the working dev shape |
| `just test-api` | — | Unchanged; no backend code moved in this phase |

## Verification

```bash
# Compose profiles parse and the tunnel-only invariant holds
just compose-check
docker compose -f docker-compose.yml -f docker-compose.prod.yml config | grep 8081   # must find nothing

# Nothing in the backend changed, but prove it
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
cd backend && uv run pytest -x -q -n auto

# Dev shape still works (Docker host only — not the Windows dev box)
just smoke

# Manual: read docs/ops/DEPLOY.md top to bottom and confirm every command in it is
# copy-pasteable with only <hostname> substituted.
```
