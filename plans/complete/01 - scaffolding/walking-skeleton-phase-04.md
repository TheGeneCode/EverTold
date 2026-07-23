# Plan: Walking Skeleton — Phase 4: Containerization

## Phase Context

Phase 4 of 4. Phases 1–3 delivered a lint/test-green monorepo where FastAPI serves the
built SPA and Playwright proves it. This phase packages that shape: multi-stage Dockerfile,
docker-compose with the `data/` volume and a commented cloudflared stub, `.env.example`,
the compose smoke script, and doc updates.
Run after `walking-skeleton-phase-03.md` is complete and all its tests pass. Strategy:
`plans/scaffolding/strategy-walking-skeleton.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

**Environment note:** Docker is NOT installed on this dev machine. Every file here must be
written and reviewed, but `docker build`/`compose up` cannot run locally — the smoke script
is the documented verification and runs on the NAS (or any Docker host). Do not attempt to
install Docker; say so in the report instead.

## Context

The deploy contract (docs/ARCHITECTURE.md §Deployment): one `app` container serving SPA +
API, `cloudflared` sidecar later, `data/` volume for SQLite, NAS-first but VPS-portable.
This phase writes that contract down as runnable infrastructure.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Deploy shape + cloudflared plan | `docs/ARCHITECTURE.md` — Deployment & ops |
| Env vars consumed by the app | `backend/src/evertold/config.py` (`EVERTOLD_DATA_DIR`, `EVERTOLD_STATIC_DIR`) |
| `.env` comment style (own line only) | user-global CLAUDE.md |
| Migration-at-boot decision | strategy index — Stack Decisions table |
| Existing ignore rules | `.gitignore` (`data/`, `.env` already covered) |

## Approach

Two-stage Dockerfile at repo root (build context needs both `frontend/` and `backend/`):
stage 1 builds the SPA on `node:24-slim`; stage 2 starts from
`ghcr.io/astral-sh/uv:python3.13-bookworm-slim`, installs the backend with
`uv sync --frozen --no-dev`, copies the SPA build to `/app/static`, and boots via a tiny
entrypoint that runs `alembic upgrade head` then uvicorn. Compose maps `./data:/data` and
`8080→8000`. The cloudflared service ships fully written but commented out (phase 12
uncomments it). Smoke test is a bash script: build, up, poll `/api/health` for
`"journal_mode":"wal"`, down.

## Implementation Steps

### Step 1 — Dockerfile + entrypoint
**Model:** opus — layer-caching order, uv flags, and boot sequencing are judgment calls a
local build can't verify on this machine.
Create `Dockerfile` at repo root:

```dockerfile
# --- Stage 1: build the SPA -------------------------------------------------
FROM node:24-slim AS frontend-build
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# --- Stage 2: backend + static bundle --------------------------------------
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim
WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    EVERTOLD_DATA_DIR=/data \
    EVERTOLD_STATIC_DIR=/app/static

COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN uv sync --frozen --no-dev --no-install-project

COPY backend/ ./
RUN uv sync --frozen --no-dev

COPY --from=frontend-build /frontend/build /app/static

COPY scripts/entrypoint.sh /app/entrypoint.sh

EXPOSE 8000
CMD ["sh", "/app/entrypoint.sh"]
```

Create `scripts/entrypoint.sh`:

```sh
#!/bin/sh
set -e

# Apply migrations before serving (baseline is empty + reversible; phase 12 adds
# the pre-migration SQLite backup required for non-empty migrations).
uv run --no-sync alembic upgrade head

exec uv run --no-sync uvicorn evertold.main:app --host 0.0.0.0 --port 8000
```

### Step 2 — .dockerignore
**Model:** haiku — mechanical list.
Create `.dockerignore` at repo root:

```
.git
data
docs
plans
scripts/compose-smoke.sh
**/node_modules
**/.svelte-kit
**/build
**/test-results
**/playwright-report
**/.venv
**/__pycache__
**/.pytest_cache
**/.ruff_cache
.env
.env.*
```

(`**/build` is fine: stage 1 rebuilds the SPA inside the image; the compose build never
needs the host's `frontend/build`.)

### Step 3 — docker-compose.yml
**Model:** opus — the deploy contract; VPS-portability and the stub must match
ARCHITECTURE.md exactly.
Create `docker-compose.yml` at repo root:

```yaml
services:
  app:
    build: .
    ports:
      - "8080:8000"
    volumes:
      - ./data:/data
    env_file:
      - .env
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')"]
      interval: 30s
      timeout: 5s
      retries: 3

  # Phase 12: Cloudflare Tunnel sidecar — uncomment and set TUNNEL_TOKEN in .env.
  # No open ports needed; remove the app "ports" mapping when going tunnel-only.
  # cloudflared:
  #   image: cloudflare/cloudflared:latest
  #   command: tunnel --no-autoupdate run
  #   environment:
  #     - TUNNEL_TOKEN=${TUNNEL_TOKEN}
  #   depends_on:
  #     - app
  #   restart: unless-stopped
```

### Step 4 — .env.example
**Model:** haiku — mechanical doc file; format rules are explicit.
Create `.env.example` at repo root — dotenv style, every comment on its own line, no
inline comments:

```
# Where SQLite (and future media) live. Inside the container this is /data,
# mounted from ./data on the host. For bare-metal dev, leave unset to default
# to the repo-relative data/ directory.
EVERTOLD_DATA_DIR=/data

# Directory of the built SPA that FastAPI serves. Inside the container this is
# baked to /app/static. For bare-metal dev, leave unset (API-only) or point at
# frontend/build to test the production shape.
EVERTOLD_STATIC_DIR=/app/static

# Cloudflare Tunnel token for the cloudflared sidecar (phase 12; leave unset
# until that service is uncommented in docker-compose.yml).
# TUNNEL_TOKEN=
```

### Step 5 — Compose smoke script
**Model:** sonnet — small script, fully specified, but polling/teardown logic deserves care.
Create `scripts/compose-smoke.sh`:

```bash
#!/usr/bin/env bash
# Compose smoke test: build + up + assert /api/health reports WAL + down.
# Requires Docker; run on the NAS or any Docker host (not the Windows dev box).
set -euo pipefail
cd "$(dirname "$0")/.."

cleanup() { docker compose down --remove-orphans; }
trap cleanup EXIT

cp -n .env.example .env 2>/dev/null || true
docker compose build
docker compose up -d

for i in $(seq 1 30); do
    if body=$(curl -fsS http://localhost:8080/api/health 2>/dev/null); then
        echo "$body"
        echo "$body" | grep -q '"journal_mode":"wal"' && { echo "SMOKE OK"; exit 0; }
        echo "SMOKE FAIL: WAL not active" >&2; exit 1
    fi
    sleep 2
done
echo "SMOKE FAIL: app never became healthy" >&2
exit 1
```

Add recipe to `justfile`:

```just
# Compose smoke test (requires Docker; runs on the NAS)
smoke:
    bash scripts/compose-smoke.sh
```

### Step 6 — Documentation updates
**Model:** haiku — mechanical doc edits from decided content.
- `README.md`: add a "Development" section — prerequisites (uv, Node 24+,
  `uv tool install rust-just`), `just setup`, `just dev-api` + `just dev-web`, `just check`
  as the pre-commit gate, `just smoke` on a Docker host; and a "Deploy" section pointing at
  `docker-compose.yml` + `.env.example`.
- `docs/ARCHITECTURE.md`: no changes needed (implementation matches it) — verify, don't
  edit, unless something genuinely diverged during phases 1–3; if it did, record the
  deviation there deliberately.

## Tests

No new automated tests in this phase (nothing here is unit-testable without Docker). The
smoke script IS the test; the existing `just check` gate must stay green.

| Check | Setup | Expected result |
|---|---|---|
| `just check` | after all edits | still fully green (this phase touches no app code) |
| `bash scripts/compose-smoke.sh` | Docker host (NAS) | prints health JSON, `SMOKE OK`, exits 0, compose torn down |
| `docker compose config` | Docker host | parses; only the `app` service active; `data/` volume present |
| Shellcheck-by-eye | review | `entrypoint.sh` and `compose-smoke.sh` are POSIX-correct; smoke script never leaves containers running (trap) |

## Verification

```
just check              # unchanged, green
just --list             # shows smoke recipe
git status              # .env NOT tracked; data/ NOT tracked; .env.example IS
```

On the NAS (or any Docker host), later: `bash scripts/compose-smoke.sh` → `SMOKE OK`.
State clearly in the completion report that the Docker path was authored but not executed
locally (no Docker on this machine).

Trivial-edit rule applies to Step 6 only; the Docker/compose/script files still get the
qa-boundary-tester review before commit.
