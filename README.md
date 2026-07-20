# Evertold

> Working title — rename freely; nothing depends on the name yet.

A self-hosted web app that helps elderly family members (**Journalers**) capture their life
memories as journal **Entries** — before it's too late — and share them with invited family
(**Viewers**). Question **Prompts** are the engine: family members write questions, the app
personalizes them with the Journaler's life facts ("What was 1972 like — you were 30 that
year?"), and serves them on a gentle cadence.

**Status:** scaffolding in progress. Research and architecture are locked; the build runs
through the phased prompts in [plans/mvp/](plans/mvp/README.md). The walking skeleton is in
place — FastAPI + SQLite in WAL mode + Alembic behind `/api/health`, and a SvelteKit static
SPA that renders it. See [Development](#development).

## The one-paragraph pitch

Commercial equivalents (StoryWorth, Remento, Storii) charge ~$99–119/year, own your family's
memories, and stop working when the subscription stops. Evertold is the same core loop —
weekly question, easy answer, family reads it — but self-hosted on the family NAS, free,
private, offline-tolerant, and extensible (voice, photos, printed books later).

## Locked-in decisions (v1)

| Area | Decision |
|---|---|
| Form factor | Installable PWA (one web app for iPhone/iPad, Android, desktop — devices are mixed/unknown) |
| Entry input | Typed text only (voice + photos are the top future features) |
| Elder login | **Steward + claim link** — a tech-comfortable family member sets everything up; the elder taps one link/QR and their device is signed in permanently. No elder-facing passwords, ever. |
| Privacy | Standing default audience per journal + one-tap per-entry override (private / specific people) |
| Viewer interaction | Follow-up questions only (attach to an entry, feed the prompt pile). Comments/reactions deferred. |
| Language | English only |
| Hosting | Family NAS via Docker Compose + Cloudflare Tunnel; identical compose moves to a VPS if it ever goes public. Hostinger *shared* hosting ruled out (PHP-only). |
| Offline | Server-authoritative sync with a client outbox + local mirror. Journaler can read + write everything offline; syncs when back online. |
| Backend | FastAPI + SQLite (WAL) + SQLAlchemy/Alembic — Python, boring, backup-friendly |
| Frontend | SvelteKit static SPA + TypeScript + Dexie (IndexedDB) + Workbox service worker |
| Data safety | Memories are sacred: soft-delete + trash only, backups + off-site copy, export always available |

Full rationale with sources: [docs/RESEARCH.md](docs/RESEARCH.md) ·
system design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) ·
design rules: [docs/UX-PRINCIPLES.md](docs/UX-PRINCIPLES.md) ·
parking lot: [docs/FUTURE-IDEAS.md](docs/FUTURE-IDEAS.md) ·
vocabulary: [GLOSSARY.md](GLOSSARY.md)

## Development

Prerequisites: [uv](https://docs.astral.sh/uv/) (manages Python 3.13 itself), Node 24+, and
the [`just`](https://just.systems) task runner:

```sh
uv tool install rust-just
just setup          # uv sync (backend/.venv) + npm install (frontend/node_modules)
```

Day-to-day you run two terminals: `just dev-api` (FastAPI on :8000) and `just dev-web`
(Vite on :5173, proxying `/api` to the backend). Open http://localhost:5173.

On Windows the recipes run through Git Bash (`set windows-shell := ["sh", "-c"]`), so the
same `justfile` works on the dev machine and on the Linux NAS.

### Task recipes

| Recipe | What it does |
|---|---|
| `just` | List all recipes |
| `just setup` | Install backend and frontend dependencies |
| `just dev-api` | Run the API with auto-reload on http://localhost:8000 |
| `just dev-web` | Run the SPA dev server on http://localhost:5173 (proxies `/api` to :8000) |
| `just test-api` | Backend tests (`pytest -x -q`) |
| `just test-web` | Frontend unit tests (Vitest) |
| `just test-e2e` | Playwright e2e against the built app (desktop Chrome + iPhone 13) |
| `just serve-prod` | Build the SPA and serve it from FastAPI on :8000 (production shape) |
| `just lint-api` | `ruff check` + `ruff format --check` |
| `just lint-web` | ESLint + Prettier check + `svelte-check` |
| `just fix-api` | Auto-fix lint and reformat the backend |
| `just fix-web` | Reformat the frontend with Prettier |
| `just build-web` | Build the SPA to `frontend/build` |
| `just migrate` | Apply Alembic migrations (`alembic upgrade head`) |
| `just revision "message"` | Create a new migration revision |
| `just smoke` | Build the image, start compose, assert `/api/health` reports WAL, tear down (needs Docker) |
| `just check` | Pre-commit gate: lint + tests, both stacks (extended in later phases) |

`just check` is the pre-commit gate — run it before every commit; it must be green with zero
warnings.

### Configuration

All settings are read from the environment with the `EVERTOLD_` prefix.

| Variable | Required | Default | Description |
|---|---|---|---|
| `EVERTOLD_DATA_DIR` | optional | `data` | Directory holding `evertold.db` and its WAL files. Relative to the working directory; the container sets `/data`. |
| `EVERTOLD_STATIC_DIR` | optional | unset | Directory of the built SPA (`frontend/build`) that the API serves in production. Unset, blank, or not a directory → the app serves the API only. |
| `EVERTOLD_DEV_SEED` | optional | `0` | Dev only. Creates a Steward and a device session at boot so the API is usable before claim/invite links exist. **Never enable in production** — it mints a live credential whose value is public. |
| `EVERTOLD_DEV_SESSION_TOKEN` | optional | `dev-steward-token` | Cookie value for the seeded dev session. Read only when `EVERTOLD_DEV_SEED=1`. Changing it between boots seeds an *additional* Steward (idempotency is keyed on the token hash) — delete the dev database if you want a clean slate. |
| `EVERTOLD_PURGE_ENABLED` | optional | `0` | Allows `purge_expired_trash` to hard-delete entries past the retention window. **Off in v1, and nothing schedules the job** — this is the single irreversible operation in the app. |
| `EVERTOLD_PURGE_RETENTION_DAYS` | optional | `30` | How long trashed entries survive before that job would consider them expired. |
| `EVERTOLD_PUBLIC_BASE_URL` | optional | `http://localhost:8000` | Absolute public origin used to build claim links and their QR codes. |
| `EVERTOLD_COOKIE_SECURE` | optional | `1` | Sets the `Secure` flag on the session cookie. Turn off **only** for plain-http local development; browsers drop `Secure` cookies on an http origin. |
| `EVERTOLD_SESSION_TTL_DAYS` | optional | `396` | Session window for everyone who is not a Steward (~13 months). A session is live while `last_seen_at + window > now`. |
| `EVERTOLD_STEWARD_SESSION_TTL_DAYS` | optional | `30` | The shorter window for a Steward, who can always re-enter a password. |
| `EVERTOLD_SESSION_TOUCH_INTERVAL_MINUTES` | optional | `60` | `last_seen_at` is only rewritten once it is older than this, so sliding renewal costs about one write per device per interval instead of one per request. |
| `EVERTOLD_LINK_TOKEN_TTL_DAYS` | optional | `14` | How long an unused claim or invite link stays valid. |
| `EVERTOLD_LOGIN_ATTEMPTS_PER_HOUR` | optional | `10` | Fixed-window limit on login and bootstrap attempts per client address. Counters are in-process and reset on restart. |
| `EVERTOLD_CLAIM_ATTEMPTS_PER_HOUR` | optional | `10` | The same limit for redeeming claim links. |

### Health check

`GET /api/health` reports the app version, confirms SQLite connectivity plus WAL mode, and
names the applied schema revision:

```sh
just dev-api
curl http://localhost:8000/api/health
# {"status":"ok","version":"0.1.0","database":{"connected":true,"journal_mode":"wal",
#  "schema_revision":"1312f37a0f4b"}}
```

`schema_revision` is the Alembic revision the database is on. It is `null` when the database
has never been migrated — a health signal rather than an error, so the endpoint still
returns 200.

WAL is enforced by a SQLAlchemy `connect` event listener, so every connection — the app's,
Alembic's, and the tests' — gets `journal_mode=WAL`, `foreign_keys=ON`, and a busy timeout.

### Accounts and sessions

A fresh instance has no accounts. The Steward creates their own by calling `bootstrap`,
which is open until the first Steward exists and answers `409` forever after — a
self-hosted family stands the instance up themselves, so there is no setup code to fetch
from a log. Everyone else (Journalers and Viewers) gets in by claim link instead; those
land in phase 2.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/auth/status` | none | `{"setup_complete": bool, "signed_in": bool}`. Never `401` — the SPA calls it before it knows anything. |
| `POST` | `/api/auth/bootstrap` | none | Create the first Steward and sign them in. `409` once one exists. |
| `POST` | `/api/auth/login` | none | Steward password login. `401` on failure, `429` when rate-limited. |
| `POST` | `/api/auth/logout` | session | Revoke this device session and clear the cookie → `204`. |
| `GET` | `/api/auth/me` | session | The signed-in person. |

```sh
curl -i -X POST http://localhost:8000/api/auth/bootstrap \
  -H 'content-type: application/json' \
  -d '{"display_name":"Sam","password":"correct-horse-battery"}'
```

Passwords are at least 12 characters and stored as argon2 hashes; session, claim, and
invite tokens are high-entropy random values stored as sha256 — the two are deliberately
different and must not be merged. A wrong password and an unknown name return the same
message, so there is no way to enumerate which Steward names are real.

The session cookie is `HttpOnly; SameSite=Lax; Secure; Path=/`, which is the whole CSRF
story for v1. Expiry is computed, not stored: a session is live while
`last_seen_at + window > now`, and the window is short for a Steward and ~13 months for
everyone else, because an elder device must never be shown a login screen.

**There is no self-service password reset** — a deliberate v1 omission. A Steward who
forgets their password writes a new hash into their row by hand:

```sh
cd backend && uv run python -c "
from evertold.auth.passwords import hash_password
from evertold.db import session_scope
from evertold.models import Person
with session_scope() as s:
    p = s.query(Person).filter_by(display_name='Sam').one()
    p.password_hash = hash_password('YOUR_NEW_PASSWORD')
    s.commit()
"
```

### Journals and entries API

Every route below requires the `evertold_session` cookie; without it the answer is `401`.
Entry writes are **journaler-only** — a Steward administers people and links, never entry
content.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/journals` | Journals you write or have been granted |
| `POST` | `/api/journals/{journal_id}/entries` | Create an entry (always starts as a draft) → `201` |
| `GET` | `/api/journals/{journal_id}/entries` | List visible entries; filters below |
| `GET` | `/api/entries/{entry_id}` | One entry |
| `PATCH` | `/api/entries/{entry_id}` | Edit `title`/`body`/`occurred_*`/`era_label`; only fields you send change |
| `POST` | `/api/entries/{entry_id}/publish` | Draft → published (idempotent) |
| `PUT` | `/api/entries/{entry_id}/visibility` | Set visibility, replacing all shares |
| `POST` | `/api/entries/{entry_id}/trash` | Soft-delete (idempotent) |
| `POST` | `/api/entries/{entry_id}/restore` | Restore from trash (idempotent) |

List filters (all optional, all combinable): `status=draft|published|trashed` (omitted means
everything except the trash), `visibility=standing|private|custom`, and `occurred_from` /
`occurred_to` as `YYYY-MM-DD`. The date bounds are inclusive and filter on **when the memory
happened**, not when it was typed, so undated entries drop out once a bound is given. Results
are newest-memory-first with undated entries last.

```sh
# with EVERTOLD_DEV_SEED=1 and a journal owned by the signed-in person
curl -b evertold_session=dev-steward-token \
  -H 'content-type: application/json' \
  -d '{"body":"the day we moved house","occurred_start":"1962-04-01"}' \
  http://localhost:8000/api/journals/YOUR_JOURNAL_ID/entries
```

Status codes follow one rule: an entry you cannot **see** is `404` (never `403`, which would
confirm it exists), one you can see but cannot **write** is `403`, and an operation blocked by
the entry's state — editing something in the trash — is `409`.

### Frontend shape

`frontend/` is a SvelteKit **static SPA** (`adapter-static` with an `index.html` fallback;
SSR and prerendering are both off in `src/routes/+layout.ts`). Elder-first design tokens
from [docs/UX-PRINCIPLES.md](docs/UX-PRINCIPLES.md) — 18px base type, 48px touch targets,
56px primary actions — live as Tailwind v4 `@theme` variables in `src/routes/layout.css`,
so every future screen inherits them. All user-facing copy belongs in `src/lib/strings.ts`.

### Production shape

In production there is no Vite: FastAPI serves the built SPA itself. Point
`EVERTOLD_STATIC_DIR` at `frontend/build` and a catch-all route serves matching files,
falling back to `index.html` so client-side deep links work. `/api/*` always wins over the
fallback, so unknown API paths stay JSON 404s rather than returning the app shell.

```sh
just serve-prod     # builds the SPA, then serves everything from http://localhost:8000
just test-e2e       # Playwright drives that same server, desktop + iPhone viewports
```

A blank `EVERTOLD_STATIC_DIR`, or one that isn't a directory, is refused: the app logs an
error and serves the API only rather than exposing its working directory.

## Deploy

One container serves everything. The multi-stage [`Dockerfile`](Dockerfile) builds the SPA on
Node, then copies it into a `uv`-managed Python image that serves both the API and those
static files; [`docker-compose.yml`](docker-compose.yml) mounts `./data` for the SQLite
database and publishes `8081 → 8000`. On boot the entrypoint applies Alembic migrations, then
starts uvicorn.

On the NAS (or any Docker host):

```sh
cp .env.example .env      # then edit if the defaults don't suit
docker compose up -d --build
curl http://localhost:8081/api/health
```

`bash scripts/compose-smoke.sh` (or `just smoke`) does that end to end — build, start, poll
until healthy, assert `"journal_mode":"wal"`, tear down — and is the acceptance check for a
deploy. The Cloudflare Tunnel sidecar is written but commented out in `docker-compose.yml`;
phase 12 enables it, sets `TUNNEL_TOKEN`, and drops the published port. The same compose file
is intended to move to a VPS unchanged.

## How the build works

Each file in `plans/mvp/` is one phase prompt. In order:

1. Open the next `phase-NN-*.md`, paste its prompt into `/plan-feature`.
2. Run `/implement-plan` on the produced plan.
3. Commit, archive the phase file to `plans/complete/mvp/`, continue.

`/implement-queue` automates the whole sequence. Thirteen phases take the project from empty
repo to a deployed, backed-up family instance; the MVP milestone (grandma writes, family
reads) lands at phase 8.
