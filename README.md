# Evertold

[![CI](https://github.com/TheGeneCode/EverTold/actions/workflows/ci.yml/badge.svg)](https://github.com/TheGeneCode/EverTold/actions/workflows/ci.yml)
[![E2E](https://github.com/TheGeneCode/EverTold/actions/workflows/e2e.yml/badge.svg)](https://github.com/TheGeneCode/EverTold/actions/workflows/e2e.yml)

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
| Entry input | Typed text, plus voice answers with private on-host transcription — **optional**: the Steward can switch recording and transcription off separately (both on by default), and a host that cannot run Whisper just leaves the transcriber unconfigured. Photos too: shrunk on the device before upload, with an optional caption that search finds. |
| Elder login | **Steward + claim link** — a tech-comfortable family member sets everything up; the elder taps one link/QR and their device is signed in permanently. No elder-facing passwords, ever. |
| Privacy | Standing default audience per journal + one-tap per-entry override (private / specific people) |
| Viewer interaction | Follow-up questions (attach to an entry, feed the prompt pile), plus one-tap emoji reactions — read back to the Journaler as a plain-English sentence, never a bare emoji. Free-text comments remain deferred. |
| Life facts & personalization | Structured facts about the Journaler (birth year, hometown, spouse, siblings, children) fill question templates through a pure, deterministic engine — **no LLM anywhere**. `{each sibling}` fans one template out into one question per person, previewed by name before anything is queued, and a queued question keeps its frozen text when a fact changes later. Facts are entered by the elder at `/about` or by the Steward; a Viewer may only *suggest* one. |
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
known defects: [docs/BACKLOG.md](docs/BACKLOG.md) ·
vocabulary: [GLOSSARY.md](GLOSSARY.md)

## Development

Prerequisites: [uv](https://docs.astral.sh/uv/) (manages Python 3.13 itself), Node 24+ (pinned in [`frontend/.nvmrc`](frontend/.nvmrc)), and
the [`just`](https://just.systems) task runner:

```sh
uv tool install rust-just
just setup          # uv sync (backend/.venv) + npm install (frontend/node_modules) + pre-commit hook
```

Day-to-day you run two terminals: `just dev-api` (FastAPI on :8000) and `just dev-web`
(Vite on :5173, proxying `/api` to the backend). Open http://localhost:5173.

`just setup` also enables the tracked git hooks in [`.githooks/`](.githooks) by setting
`core.hooksPath` (re-run `just install-hooks` on a fresh clone). The pre-commit hook has three
stages: it auto-formats staged files with `fix-api`/`fix-web` (CI's lint jobs run
`ruff format --check` / `prettier --check` ahead of tests, so formatting drift fails the whole
run in seconds), scans the staged diff with gitleaks, and, for the maintainer only, scans
against an untracked `.publish-denylist`. The commit-msg hook runs the same denylist scan on the
message. Installing [gitleaks](https://github.com/gitleaks/gitleaks)
(`winget install Gitleaks.Gitleaks`) is recommended but optional: without it the hook only
warns, and CI's `secrets` job scans the full history anyway.

On Windows the recipes run through Git Bash (`set windows-shell := ["sh", "-c"]`), so the
same `justfile` works on the dev machine and on the Linux NAS.

### Task recipes

| Recipe | What it does |
|---|---|
| `just` | List all recipes |
| `just setup` | Install backend and frontend dependencies, and the git hooks |
| `just install-hooks` | Point git at the tracked `.githooks/` dir (`core.hooksPath`): format, gitleaks, denylist scan on commit |
| `just secret-scan` | gitleaks over the full git history with `.gitleaks.toml` (what CI's `secrets` job runs; needs gitleaks installed) |
| `just privacy-scan` | Maintainer-only: needs an untracked `.publish-denylist`; prints SKIPPED and exits 0 otherwise |
| `just dev-api` | Run the API with auto-reload on http://localhost:8000 (claim links point at :5173, where the SPA's `/join` route lives) |
| `just dev-web` | Run the SPA dev server on http://localhost:5173 (proxies `/api` to :8000) |
| `just dev-api-lan <ip>` / `just dev-web-lan` | Same as above, but bound to `0.0.0.0` with claim links pointing at `<ip>` instead of `localhost`, so a QR code scanned from another device (testing the join flow on a phone) can actually resolve — `localhost` in a link only ever means "this device". Pass your machine's LAN IP. |
| `just test-api` | Backend tests (`pytest -x -q -n auto`, parallelized via pytest-xdist) |
| `just test-web` | Frontend unit tests (Vitest) |
| `just ci-api` | The backend gate the way CI runs it — Linux container, uv-managed CPython, 4-CPU quota (needs Docker). Reproduces CI-only failures without a push. See [Reproducing CI locally](#reproducing-ci-locally). |
| `just test-e2e` | Playwright e2e against the built app (desktop Chrome + iPhone 13) |
| `just serve-prod` | Build the SPA and serve it from FastAPI on :8000 (production shape) |
| `just lint-api` | `ruff check` + `ruff format --check` |
| `just lint-web` | ESLint + Prettier check + `svelte-check` |
| `just fix-api` | Auto-fix lint and reformat the backend |
| `just fix-web` | Reformat the frontend with Prettier |
| `just build-web` | Build the SPA to `frontend/build` |
| `just icons` | Regenerate the PWA icons from `frontend/static/icons/icon.svg` (output is committed) |
| `just migrate` | Apply Alembic migrations (`alembic upgrade head`) |
| `just revision "message"` | Create a new migration revision |
| `just rebuild-index` | Rebuild the full-text search index from `entry` (run after restoring from backup) |
| `just smoke` | Build the image, start compose, assert `/api/health` reports WAL, tear down (needs Docker) |
| `just smoke-worker` | Build the transcriber image and transcribe real audio offline (needs Docker). See [`docs/ops/TRANSCRIPTION.md`](docs/ops/TRANSCRIPTION.md#checking-the-image). |
| `just prod-up` / `just prod-rebuild` / `just prod-down` / `just prod-logs` | Bring up / rebuild / stop / tail the production (tunnel-only) stack |
| `just nas-env` | Copy the local `.env` to the NAS checkout and chmod it 600. See [`docs/ops/UPDATE.md`](docs/ops/UPDATE.md#push-button-from-the-dev-box). |
| `just nas-deploy` | Push-button deploy: sync `.env`, run the NAS updater over ssh, wait for health, report the real outcome |
| `just nas-logs` | Tail the NAS stack's logs from the dev box, without ssh'ing in by hand |
| `just demo` | One-command demo environment — seed, start both servers, open the browser signed in. See [Demo environment](#demo-environment). |
| `just demo-seed` | Re-seed the demo data without touching running servers |
| `just demo-resume` | Start the servers against the database that is already there — no wipe, no re-seed (use after `just ckpt-restore`) |
| `just demo-stop` | Stop the servers `just demo` started |
| `just ckpt-enable` / `just ckpt-save` / `just ckpt-restore` / `just ckpt-list` / `just ckpt-delete` / `just ckpt-show` | Named test-state snapshots. See [Test-state checkpoints](#test-state-checkpoints). |
| `just test-api-fast` | Backend tests minus the `ops` marker — `check-fast`'s backend leg |
| `just test-api-ops` | Only the `ops` tests (scripts, compose, deploy), run serially |
| `just check-fast` | Per-change gate: `lint-api` + `test-api-fast` + `lint-web` + `test-web` (~5 min, no browser) |
| `just check-e2e-smoke <specs>` | Playwright against named specs only, desktop + iPhone (e.g. `just check-e2e-smoke e2e/auth.spec.ts`) |
| `just test-matrix` | The full five-profile device matrix (audit specs on iPad, Android, small laptop, both 200% font-scale phones). Nightly in CI; run by hand for shared-layout work |
| `just test-matrix-fast` | The device matrix trimmed to the two 200% font-scale profiles — `check-full`'s device-matrix leg |
| `just check-full` | The whole gate: `check-fast` + `test-e2e` + `test-matrix-fast` + `audit` (~25 min) |
| `just check` | Alias for `just check-full` |

The gate comes in tiers, sized by how long a command can run where it runs:

- **`just check-fast`** (~5 minutes) — both stacks' lint and unit tests, no browser. Run it
  after every change; it is what `/implement-plan` Step 4 and the qa-boundary-tester handoff
  run. CI enforces a *superset*: `ci.yml` runs the unfiltered `just test-api`, so the `ops` tests `check-fast` skips still gate every push.
- **`just check-e2e-smoke <specs>`** — Playwright, narrowed to the specs a change touches, for
  changes a browser can break.
- **`just check-full`** (~25 minutes; `just check` is an alias) — everything, including both
  Playwright halves and the dependency audit. Run it before pushing; it must be green with zero
  warnings. Its device-matrix leg is `test-matrix-fast`, the two 200% font-scale profiles — the
  only two that have ever caught a distinct failure. The other three (`ipad`, `laptop-small`,
  `android-pixel`) are not skipped, only moved: `e2e.yml` runs the full five every night, so
  there is no reason to pay for them twice. See
  [`docs/TEST-PERFORMANCE.md`](docs/TEST-PERFORMANCE.md) §T5 for the per-profile evidence.

`check-full` is deliberately the human's tier. An agent running `/implement-plan` cannot issue a
Bash command longer than 600 seconds, which is the whole reason the tiers exist — see
[`docs/TEST-PERFORMANCE.md`](docs/TEST-PERFORMANCE.md) §T2.

### Continuous integration

The main workflows, in [`.github/workflows/`](.github/workflows/):

| Workflow | Trigger | What it runs |
|---|---|---|
| `ci.yml` | Push to `main`, every pull request, manual dispatch | Backend job: `just lint-api`, `just test-api`. Frontend job: `just lint-web`, `just test-web`, `just build-web`. The two jobs run in parallel. Together those four checks are `just check-fast` plus the `ops` tests it deselects — CI runs the backend suite unfiltered. |
| `e2e.yml` | Nightly at 07:17 UTC when `main` has moved since the last green run; manual dispatch always runs | `just test-e2e` and `just test-matrix`, one runner each. Uploads the Playwright HTML report and failure traces as artifacts (7-day retention). A one-minute gate job skips the suites when HEAD already passed. The browser install is retried up to 3 times at 4 min each, capped at 15 min. |
| `worker-image.yml` | Push to `main` or pull request touching `worker/transcriber/**` or the workflow itself; manual dispatch | `just smoke-worker`: builds the transcriber image, transcribes real audio with no network, fails on any outbound attempt. |

Every step invokes a **`just` recipe**, never the underlying command — so CI and
`just check` cannot drift apart. `backend/tests/test_ci_workflow.py` enforces exactly that:
it fails if a workflow ever calls `uv run pytest`, `npm run lint`, `npx playwright test` (and
friends) directly, or names a recipe the `justfile` does not define.

#### Reproducing CI locally

`just lint-api test-api` on Windows and `just lint-api test-api` on the runner are not the
same run, and the gap has cost several red builds: the runner is Linux, has four vCPUs, and
uses a **uv-managed CPython** whose bundled SQLite is a different version from the one a
Windows CPython ships. Failures that live in that gap — a thread-scheduling race that only
loses the coin-flip under contention, a POSIX path or permission assumption, a `PRAGMA`
whose behaviour changed between SQLite releases — pass locally every time and fail on push.

`just ci-api` closes it. It runs the real `lint-api` and `test-api` recipes inside
`ghcr.io/astral-sh/uv:bookworm` with the runner's interpreter and a 4-CPU quota, so `-n auto`
still starts one worker per *host* core and contends harder than the runner does. About five
minutes, no push, no queue. Two things it does **not** cover: the frontend job, and anything
that depends on the runner image itself (preinstalled tooling, GitHub-provided secrets).

Pin the interpreter or the reproducer lies: with the image's own Debian python (SQLite 3.40)
`tests/test_db_optimize.py` fails against a suite that is perfectly green in CI. That is why
the recipe passes `UV_PYTHON_PREFERENCE=only-managed`.

The Playwright suites are deliberately out of the push gate — they run for tens of minutes,
and a gate that slow gets switched off. Node is pinned once in
[`frontend/.nvmrc`](frontend/.nvmrc), which both `actions/setup-node` and a local `nvm use`
read.

### Demo environment

`just demo` collapses the whole test-setup loop into one command:

1. Wipes and rebuilds the local database (backed up first, never deleted)
2. Applies migrations and loads the prompt reservoir
3. Seeds a full family — a Steward, two Journalers, four Viewers, entries in every
   share/trash/draft state, and a full prompt pile
4. Starts the API (`:8000`) and the Vite dev server (`:5173`), each in its own PowerShell
   window so `--reload` output stays readable
5. Opens the default browser already signed in as the chosen persona (Marjorie by default)

```powershell
just demo                          # seed + launch, sign in as Marjorie
just demo -Persona ruth            # sign in as a different persona
just demo -Persona steward         # sign in at the Steward login screen
just demo -Bulk 200 -NoBrowser     # add 200 filler entries for paging/search testing, skip the browser
just demo -Force                   # reset even if the existing db has no .demo-seed marker
just demo-resume                   # relaunch WITHOUT re-seeding, keeping the current database
just demo-stop                     # stop both servers
```

Every `just demo` run starts from a fresh fixture — step 1 wipes whatever was there. To come
back to a state you built by hand or restored from a checkpoint, use `just demo-resume`
(`scripts/demo.ps1 -NoSeed`): same two servers, same browser, but the database on disk is left
exactly as it is. It refuses if there is no database yet, since there would be nothing to
resume.

The seeded cast:

| Persona | Role | What makes them interesting to test |
|---|---|---|
| Demo Steward | Steward + Viewer | Also reads Marjorie's journal (in her Everyone audience) — exercises the shell switcher between admin and the reading side |
| Marjorie Hale | Journaler | Daily cadence; three audiences (Everyone, Grandchildren, Just Ruth) |
| Harold Hale | Journaler | Every-3-days cadence; single default audience |
| Ruth Alvarez | Viewer | In Marjorie's default audience *and* the narrow "Just Ruth" one — sees standing plus private entries |
| Alan Hale | Viewer | Reads both journals; in Marjorie's Grandchildren audience and Harold's Family audience |
| Dana Kim | Viewer | Has a Grant on Marjorie's journal but is deliberately **not** in the default audience — the "a grant alone isn't enough" case |
| Sam Okafor | Viewer | Harold's journal only |

**Local testing only.** The Steward login is `"Demo Steward"` / `demo-password`, and every
claim link `just demo` prints is public by construction — never point the seeder at a real
instance. `--reset` (on by default) refuses to touch a database that lacks the `.demo-seed`
marker unless `--force` is passed, and always renames the old file to
`evertold.db.pre-demo-reset.bak` rather than deleting it.

Each claim link is single-use — re-run `just demo` for fresh ones. One browser holds one
session, so open a second persona in a private window rather than a second tab.

For search/paging volume without restarting the servers: `just demo-seed -- --bulk 200`.

### Test-state checkpoints

A checkpoint is a verified snapshot of one whole local instance — including device sessions —
that you can freeze, break, and revert to. Unlike `just demo-seed`, a restore leaves every
signed-in device still signed in, so a test cycle never re-claims:

```powershell
just ckpt-enable                                # once: mark this instance as disposable
# ...build a family through the app...
just ckpt-save alpha-1 --note "before the invite flow"
# ...run the test that dirties everything...
just demo-stop                                  # restore needs the database closed
just ckpt-restore alpha-1                       # back to alpha-1, undoable, devices still signed in
just demo-resume                                # back into the app WITHOUT re-seeding over it
```

See [`docs/ops/CHECKPOINTS.md`](docs/ops/CHECKPOINTS.md) for the full workflow, safety
guarantees, and schema-drift behavior. This is a testing tool, not a backup — backups are
[`docs/ops/BACKUPS.md`](docs/ops/BACKUPS.md).

### Configuration

All settings are read from the environment with the `EVERTOLD_` prefix. `just demo`
introduces no new variables of its own — it sets `EVERTOLD_PUBLIC_BASE_URL` for you; see
[Demo environment](#demo-environment).

| Variable | Required | Default | Description |
|---|---|---|---|
| `EVERTOLD_DATA_DIR` | optional | `data` | Directory holding `evertold.db` and its WAL files. Relative to the working directory; the container sets `/data`. |
| `EVERTOLD_STATIC_DIR` | optional | unset | Directory of the built SPA (`frontend/build`) that the API serves in production. Unset, blank, or not a directory → the app serves the API only. |
| `EVERTOLD_DEV_SEED` | optional | `0` | Dev only. Creates a Steward (doubling as their own Journaler) with a device session, a journal, and a starter set of life facts (self, hometown, spouse, two siblings — mirrors `shared/template-cases.json`'s "full" case) at boot, so the API and personalization/fan-out prompts are usable before claim/invite links or a fact-entry screen exist. **Never enable in production** — it mints a live Steward credential. Boot is refused when it is on together with `EVERTOLD_COOKIE_SECURE=1` (as are `EVERTOLD_DEV_MAILBOX_API` and `EVERTOLD_DEV_SEED_API`), so it only runs on plain-http local setups. This is a single-person boot-time fixture for exercising the API; `just demo` (see [Demo environment](#demo-environment)) is the multi-person environment for hands-on testing. |
| `EVERTOLD_DEV_SESSION_TOKEN` | with `EVERTOLD_DEV_SEED=1` | *(unset)* | Cookie value for the seeded dev session. Read only when `EVERTOLD_DEV_SEED=1`, and then required: boot is refused if it is blank or the old public default `dev-steward-token`. Pick any private value (`openssl rand -hex 16`); the curl examples below read it from your shell as `$EVERTOLD_DEV_SESSION_TOKEN`. Changing it between boots seeds an *additional* Steward, journal, and fact set (idempotency is keyed on the token hash) — delete the dev database if you want a clean slate. |
| `EVERTOLD_PURGE_ENABLED` | optional | `0` | Allows `purge_expired_trash` to hard-delete entries past the retention window. **Off in v1, and nothing schedules the job** — this is the single irreversible operation in the app. |
| `EVERTOLD_PURGE_RETENTION_DAYS` | optional | `30` | How long trashed entries survive before that job would consider them expired. |
| `EVERTOLD_PUBLIC_BASE_URL` | optional | `http://localhost:8000` | Absolute public origin used to build claim links and their QR codes. The default is the API's own origin (correct behind `serve-prod`/the Cloudflare Tunnel, where there's one origin); `just dev-api` overrides it to `http://localhost:5173` since claim links must point at the Vite dev server, not the API port. |
| `EVERTOLD_SOURCE_URL` | optional | `https://github.com/TheGeneCode/EverTold` | Source link on the About screen (AGPL-3.0 §13). Set it to your fork's source if you run modified code. Blank or non-http(s) is refused at boot. |
| `EVERTOLD_COOKIE_SECURE` | optional | `1` | Sets the `Secure` flag on the session cookie. Turn off **only** for plain-http local development; browsers drop `Secure` cookies on an http origin. |
| `EVERTOLD_SESSION_TTL_DAYS` | optional | `396` | Session window for everyone who is not a Steward (~13 months). A session is live while `last_seen_at + window > now`. |
| `EVERTOLD_STEWARD_SESSION_TTL_DAYS` | optional | `30` | The shorter window for a Steward, who can always re-enter a password. |
| `EVERTOLD_SESSION_TOUCH_INTERVAL_MINUTES` | optional | `60` | `last_seen_at` is only rewritten once it is older than this, so sliding renewal costs about one write per device per interval instead of one per request. |
| `EVERTOLD_LINK_TOKEN_TTL_DAYS` | optional | `14` | How long an unused claim or invite link stays valid. |
| `EVERTOLD_SETUP_CODE` | optional | minted | First-run setup code `/api/auth/bootstrap` requires. Unset or blank: Evertold mints one into the data dir and logs it on every boot until a Steward exists. |
| `EVERTOLD_LOGIN_ATTEMPTS_PER_HOUR` | optional | `10` | Fixed-window limit on login and bootstrap attempts per client address. Counters are in-process and reset on restart. |
| `EVERTOLD_CLAIM_ATTEMPTS_PER_HOUR` | optional | `10` | The same limit for redeeming claim links. |
| `EVERTOLD_PASSWORD_RESET_ATTEMPTS_PER_HOUR` | optional | `10` | The same limit for `/auth/forgot` and `/auth/reset`, each on its own bucket. |
| `EVERTOLD_SYNC_ATTEMPTS_PER_MINUTE` | optional | `120` | Fixed-window limit on `/api/sync/pull` and `/api/sync/push`, bucketed per device session (falling back to client address when unauthenticated) rather than per address — a whole household behind one NAT must never throttle itself. |
| `EVERTOLD_SEARCH_ATTEMPTS_PER_MINUTE` | optional | `60` | The same per-session limit for `/api/search`. |
| `EVERTOLD_ATTACHMENTS_DIR` | optional | `<data_dir>/attachments` | Where attachment blobs (photos, voice recordings) live, content-addressed by sha256. Rides the same NAS bind mount and restic snapshot as the database with no ops change — but Litestream does **not** cover this path, only the SQLite file; see `docs/ops/BACKUPS.md`. |
| `EVERTOLD_MAX_ATTACHMENT_BYTES` | optional | `33554432` (32 MiB) | Per-file ceiling for one attachment upload, enforced while the upload streams (not from a declared length). Its own setting, separate from `EVERTOLD_MAX_UPLOAD_BYTES` (a whole family's import archive) and the default request-body ceiling — 32 MiB holds a high-resolution photo scan or several minutes of compressed audio. |
| `EVERTOLD_ATTACHMENT_UPLOADS_PER_HOUR` | optional | `200` | Fixed-window limit on `POST /api/entries/{id}/attachments`, bucketed per device session like sync and search. A disk-fill guard rather than an abuse ceiling — generous enough that scanning a shoebox of photographs in one sitting never trips it. |
| `EVERTOLD_LOG_LEVEL` | optional | `INFO` | One of `DEBUG`/`INFO`/`WARNING`/`ERROR`/`CRITICAL`. An unrecognised value is refused at boot. Every log line is redacted for tokens/secrets/passwords and access-log query strings are dropped wholesale — see `docs/ops/HARDENING.md`. |
| `EVERTOLD_CADENCE_ENABLED` | optional | `1` | Runs the APScheduler job that surfaces "Today's question" on each journal's own schedule. Set to `0` to disable the background thread entirely; on-demand "give me a question" keeps working either way. The test suite forces it off. |
| `EVERTOLD_CADENCE_TICK_MINUTES` | optional | `15` | How often that job wakes up (1–1440). It is a sweep, not an alarm clock: each wake checks every journal against its own cadence and timezone, so this only bounds how late a question can be. |
| `EVERTOLD_DB_OPTIMIZE_ENABLED` | optional | `1` | Keeps SQLite's query planner statistics current with `PRAGMA optimize`. `0` turns the maintenance tick off entirely; every screen and flow still works, queries just get planned from guesses as the journal grows. The test suite forces it off. |
| `EVERTOLD_DB_OPTIMIZE_TICK_HOURS` | optional | `24` | How often that tick runs (1–168 hours). SQLite suggests once per day or once per hour for a long-lived connection; the pragma is idempotent, so a tighter interval only costs a cheap no-op. |
| `EVERTOLD_MAIL_ENABLED` | optional | `1` | Master switch for all outbound email. `0` means nothing is ever enqueued or sent; every screen and flow still works. The test suite forces it off. |
| `EVERTOLD_SMTP_HOST` | optional | unset | Provider-agnostic SMTP relay host. Leave unset (and `EVERTOLD_DEV_MAILBOX=0`) to run with no email transport at all — `enqueue()` becomes a no-op rather than accumulating a backlog. |
| `EVERTOLD_SMTP_PORT` | optional | `587` | SMTP relay port. |
| `EVERTOLD_SMTP_USERNAME` / `EVERTOLD_SMTP_PASSWORD` | optional | unset | Relay credentials, if the relay requires auth. |
| `EVERTOLD_SMTP_USE_TLS` | optional | `1` | STARTTLS on an already-open connection (port 587). Mutually exclusive with `EVERTOLD_SMTP_USE_SSL`. |
| `EVERTOLD_SMTP_USE_SSL` | optional | `0` | Implicit TLS from the first byte (port 465). Setting both this and `EVERTOLD_SMTP_USE_TLS` is refused at boot. |
| `EVERTOLD_SMTP_TIMEOUT_SECONDS` | optional | `15` | Socket timeout for the SMTP connection. |
| `EVERTOLD_MAIL_FROM` / `EVERTOLD_MAIL_FROM_NAME` | optional | `evertold@localhost` / `Evertold` | The envelope address and display name family members see and may reply to. |
| `EVERTOLD_DEV_MAILBOX` | optional | `0` | Dev only. Write each outgoing message to `data/dev-mail/*.json` instead of contacting a relay. |
| `EVERTOLD_DEV_MAILBOX_API` | optional | `0` | Dev only. Mounts `GET /api/dev/mailbox` so the e2e suite can read that directory, and gates `POST /api/dev/run-jobs` which runs one digest sweep + one email-worker tick synchronously for deterministic delivery testing. **Never enable in production** — the mailbox route serves every emailed link in plaintext. |
| `EVERTOLD_EMAIL_TICK_MINUTES` | optional | `5` | How often the outbox worker wakes (1–1440). Unlike the cadence job it does **not** run at boot, so a restart cannot flush a backlog before an operator can intervene. |
| `EVERTOLD_EMAIL_MAX_ATTEMPTS` | optional | `5` | Attempts include the first try. Past this a job becomes a dead letter, visible to the Steward in admin, and is never retried automatically. |
| `EVERTOLD_EMAIL_BACKOFF_BASE_MINUTES` | optional | `5` | Exponential backoff base: attempt N waits `base * 2^(N-1)` minutes, capped at 24 hours. |
| `EVERTOLD_EMAIL_BATCH_SIZE` | optional | `20` | How many jobs one worker tick will attempt. |

### Email

Email is optional for every person and optional for the instance as a whole — no address is
ever required, and every screen and flow works with mail off. Leave `EVERTOLD_SMTP_HOST`
unset (and `EVERTOLD_DEV_MAILBOX=0`) to run with no email at all: `mail.queue.enqueue()`
becomes a logged no-op instead of accumulating a backlog. A message that fails to send
retries with exponential backoff and, past `EVERTOLD_EMAIL_MAX_ATTEMPTS`, becomes a dead
letter — visible (and revivable) from the Steward's admin screen (phase 6).

Three messages are queued automatically today: a **nudge** when the cadence tick surfaces a
fresh question (one per question, ever), an **answered notice** to the family member whose
question an entry answers, and an **asked notice** ("Ruth has a question for you") to the
journal's writer the moment a family member asks one. All three are opt-out per person, and
all three are queued as ids only — the words are assembled when the worker sends, re-reading
the rows and re-applying the visibility (or "still waiting") rule, so an entry made private, or
a question already answered, after it was queued is silently never mailed. Phase 7 adds the
elder-facing side: a Viewer sets their email and toggles nudge/digest/answered-notice/asked-
notice in Settings (same `SettingsSheet` both shells share), a signed-out arrival opening an
email deep link with a dead session lands on `/needs-link` rather than a password screen, and
every unsubscribe link works at `/unsubscribe` with no login at all.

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
which needs the **setup code** until the first Steward exists and answers `409` forever
after. The code is `EVERTOLD_SETUP_CODE` if set, otherwise one Evertold mints into the data
directory and prints in the log on every boot until setup is done (`docker compose logs app`).
Everyone else (Journalers and Viewers) gets in by [claim link](#claim-links)
instead — they never have a password at all.

`EVERTOLD_DEV_SEED` predates all of this. It exists only to make the API exercisable before
real sessions were available, and real bootstrap/claim flows have superseded it: **leave it
at `0`**. When enabled it creates a live Steward session for the cookie value in
`EVERTOLD_DEV_SESSION_TOKEN`, and the app refuses to boot with it on an https
(`EVERTOLD_COOKIE_SECURE=1`) deployment.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/auth/status` | none | `{"setup_complete": bool, "signed_in": bool}`. Never `401` — the SPA calls it before it knows anything. |
| `POST` | `/api/auth/bootstrap` | none | Create the first Steward and sign them in; body needs `setup_code`. `403` on a wrong code, `409` once a Steward exists. |
| `POST` | `/api/auth/login` | none | Steward password login. `401` on failure, `429` when rate-limited. |
| `POST` | `/api/auth/forgot` | none | Request a password-reset link by Steward name. Always `202` with the same body, whether or not the name matched — see below. `429` when rate-limited. |
| `POST` | `/api/auth/reset` | none | Redeem a reset link and set a new password; revokes every other live session for that Steward and signs this device in. `400` for any unusable/wrong-purpose/ineligible token, `429` when rate-limited. |
| `POST` | `/api/auth/logout` | session | Revoke this device session and clear the cookie → `204`. |
| `GET` | `/api/auth/me` | session | The signed-in person. |
| `PATCH` | `/api/auth/me` | session | Self-edit contact details (`email`, `phone`); only fields you send change, and an explicit `null` clears one. |
| `GET` | `/api/auth/help-contact` | session | `{"steward_name", "phone"}` for the "Need help? Call ⟨Steward⟩" footer. Signed-in, **not** Steward-only — the Journaler who sees the footer has no admin scope. |

```sh
curl -i -X POST http://localhost:8000/api/auth/bootstrap \
  -H 'content-type: application/json' \
  -d '{"display_name":"Sam","password":"correct-horse-battery","setup_code":"ABCD-EFGH-JKMN"}'
```

Passwords are at least 12 characters and stored as argon2 hashes; session, claim, and
invite tokens are high-entropy random values stored as sha256 — the two are deliberately
different and must not be merged. A wrong password and an unknown name return the same
message, so there is no way to enumerate which Steward names are real.

The session cookie is `HttpOnly; SameSite=Lax; Secure; Path=/`, which is the whole CSRF
story for v1. Expiry is computed, not stored: a session is live while
`last_seen_at + window > now`, and the window is short for a Steward and ~13 months for
everyone else, because an elder device must never be shown a login screen.

**Password reset** is self-service by email: `/forgot-password` takes a display name and,
if it matches a live Steward who has an email on file and mail is configured, queues a
reset link — but the response is identical either way (`202`, same body), so no caller,
including one who typed a real Steward's name, learns from it whether that name matched,
whether the match has an email on file, or whether mail is configured. Opening the link
lands on `/reset-password`, which sets the new password, revokes every other live session
for that Steward (a reset is also the recovery path after a suspected compromise), and
signs the browser in directly. When a Steward has no email on file or the SMTP relay is
down, the floor below still works — a family member with `docker exec` access writes a new
hash into their row by hand:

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

### Claim links

Nobody but the Steward ever types a password. Everyone else gets a **single-use link**:
the Steward creates the person, hands over the URL (copied, texted, or scanned as a QR),
and one open turns into a device session that lasts about thirteen months.

The token rides in the URL **fragment** — `https://your-host/join#<token>` — which browsers
never send to a server, so it cannot land in an access log, a proxy log, or a `Referer`
header. The page reads it from `location.hash`, POSTs it to `/api/auth/claim`, and wipes it
from the address bar.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/auth/claim` | none | Redeem a link and sign in. `400` when unusable, `429` when rate-limited. |

Rules worth knowing:

- **Single use.** Redeeming stamps the token spent, in the same transaction that mints the
  session — a failure part-way rolls both back rather than burning someone's only link.
- **Re-issuing kills the old link.** Sending a fresh link is the recovery path for one that
  leaked or got lost, so the previous one dies at that moment instead of staying live.
- **Unknown, already-used, and expired are one answer.** The API says only "unusable" and
  names the Steward to ask; distinguishing them would let a stranger probe for real tokens.
- Links expire after `EVERTOLD_LINK_TOKEN_TTL_DAYS` (default 14).

### Steward admin API

Everything under `/api/admin` requires a signed-in **Steward**. A signed-in Journaler or
Viewer gets `403` (they are already known, so there is nothing to hide); an anonymous caller
gets the usual `401`.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/admin/people` | Everyone, with role, journal, device count, newest link state. `?include_removed=true` also returns removed people |
| `POST` | `/api/admin/people/journaler` | Create a Journaler + their journal + a "Family" audience, and issue a claim link |
| `POST` | `/api/admin/people/viewer` | Create a Viewer with a grant and audience membership, and issue an invite link |
| `POST` | `/api/admin/people/{id}/journal` | Give somebody who already exists a journal of their own (`409` if they already write one), and issue a claim link |
| `GET` | `/api/admin/people/{id}/removal-impact` | What removing this person would do: their written journal (if any), entry/reader/read/device counts, and whether removal is blocked |
| `DELETE` | `/api/admin/people/{id}` | Take them out of the family — soft delete, reversible. Refuses (`409`) removing yourself or the last Steward |
| `POST` | `/api/admin/people/{id}/restore` | Put a removed person back; their journal (if any) un-retires with cadence off |
| `GET` | `/api/admin/people/{id}/links` | Link history — state only, **never** a token or URL |
| `POST` | `/api/admin/people/{id}/links` | Re-issue a link (invalidates prior unused ones) |
| `GET` | `/api/admin/people/{id}/devices` | Devices, including revoked ones |
| `DELETE` | `/api/admin/devices/{id}` | Revoke a device; idempotent |
| `GET`/`POST` | `/api/admin/journals/{id}/audiences` | List / create audiences |
| `PATCH` | `/api/admin/audiences/{id}` | Rename, and/or replace membership |
| `PUT` | `/api/admin/journals/{id}/default-audience` | Set (or clear) the standing default |
| `GET` | `/api/admin/journals/{id}` | One journal's settings, including its cadence (a Steward is not a member of any journal, so `GET /api/journals` cannot answer this) |
| `GET`/`POST` | `/api/admin/journals/{id}/prompts` | The full pile in every state / add a custom question, authored by the Steward |
| `POST` | `/api/admin/journals/{id}/prompts/preview` | What a template would queue — count and exact questions. Writes nothing |
| `POST` | `/api/admin/journals/{id}/prompts/fanout` | Queue one question per collection member (`{each sibling}`) → `201`; all of them or none |
| `PATCH` | `/api/admin/prompts/{id}` | Move a custom question to a new pile position (reservoir questions are `409`) |
| `POST` | `/api/admin/prompts/{id}/retire` | Retire a question to the 30-day trash; soft delete, idempotent |
| `PATCH` | `/api/admin/journals/{id}/cadence` | How often the journal surfaces a question, and in which timezone |
| `POST` | `/api/admin/links/qr` | Render a claim URL as an SVG QR code |

```sh
# create Grandma and get her claim link (cookie jar from the bootstrap call above)
curl -s -b jar -X POST http://localhost:8000/api/admin/people/journaler \
  -H 'content-type: application/json' -d '{"display_name":"Grandma"}'
# {"person":{...},"link":{"id":"...","purpose":"claim",
#  "url":"http://localhost:5173/join#<token>","expires_at":"..."}}
```

Under `just dev-api`, `link.url` points at :5173 (the Vite dev server, where `/join` lives),
not the API's own :8000 — see `EVERTOLD_PUBLIC_BASE_URL` above.

The claim URL is returned **once**, by the endpoint that issues it. It is never in the link
listing: a raw token exists exactly at issue time, and a Steward who loses it re-issues.
The QR endpoint therefore takes the URL in a POST body rather than a path or query
parameter — same reasoning as the fragment. Its response carries `Cache-Control: no-store`.

Audiences can be created, renamed, and re-membered, but **not deleted** in v1: entries are
shared with audiences, and a cascading delete would quietly unshare memories.

### Journals and entries API

Every route below requires the `evertold_session` cookie; without it the answer is `401`.
Entry writes are **journaler-only** — a Steward administers people and links, never entry
content.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/journals` | Journals you write or have been granted |
| `POST` | `/api/journals/{journal_id}/entries` | Create an entry (always starts as a draft) → `201` |
| `GET` | `/api/journals/{journal_id}/entries` | A bounded page of visible entries; filters and paging below |
| `GET` | `/api/journals/{journal_id}/audiences` | Journaler-only: group names for the visibility picker |
| `GET` | `/api/journals/{journal_id}/readers` | Journaler-only: people (viewer grants only) who can be named on one entry |
| `GET` | `/api/entries/{entry_id}` | One entry |
| `PATCH` | `/api/entries/{entry_id}` | Edit `title`/`body`/`occurred_*`/`era_label`; only fields you send change |
| `POST` | `/api/entries/{entry_id}/publish` | Draft → published (idempotent) |
| `PUT` | `/api/entries/{entry_id}/visibility` | Set visibility, replacing all shares |
| `POST` | `/api/entries/{entry_id}/trash` | Soft-delete (idempotent) |
| `POST` | `/api/entries/{entry_id}/restore` | Restore from trash (idempotent) |
| `GET` | `/api/journals/{journal_id}/prompts/today` | Journaler-only: today's question, or `null` when none is offered |
| `POST` | `/api/journals/{journal_id}/prompts/draw` | Journaler-only: pull a question on demand; `{"shuffle": true}` asks for a different one |
| `POST` | `/api/journals/{journal_id}/prompts/preview` | Journaler-only: what a template would queue — count and exact questions. Writes nothing |
| `POST` | `/api/journals/{journal_id}/prompts/fanout` | Journaler-only: queue one question per collection member → `201`; all of them or none |

The prompt routes are **online-only by design**. Everything else about an elder's pile syncs
through the offline outbox, but a fan-out expands against their life facts as those stand
*right now* and writes N rows in one transaction — neither is a decision a client mirror can
make, and a fan-out replayed later would queue against a collection nobody previewed. So
`preview` plans without writing (safe behind a keystroke debounce) and `fanout` commits the
whole set or none of it. A template with no `{each …}` in it falls through to an ordinary
single compose with `parent: null`, so the composer calls one endpoint whatever was typed.
An empty collection or two collections in one template is a `409` with plain-language copy.

The two listing routes above are read-only and exist because the Steward's `/api/admin/...`
audience routes are privilege-gated, while the Journaler is the only person who ever sets an
entry's visibility. They answer `404` (never `403`) for a journal you do not write, and
`/readers` lists **viewer grants only** — a Steward's grant administers a journal, it does not
read it.

List filters (all optional, all combinable): `status=draft|published|trashed` (omitted means
everything except the trash), `visibility=standing|private|custom`, and `occurred_from` /
`occurred_to` as `YYYY-MM-DD`. The date bounds are inclusive and filter on **when the memory
happened**, not when it was typed, so undated entries drop out once a bound is given.

`order` picks the sort (default `occurred`): `occurred` is the memory timeline — newest-memory-first
with undated entries last — while `order=written` lists newest-*typed*-first, which is what the
Journaler's "My Journal" shows so a just-written, still-undated entry does not sink below every
dated one.

The list is paged: `limit` (1–500, default 100) and `offset` (default 0) bound the page, and
the response is an envelope rather than a bare array —

```json
{
  "items": [{ "id": "…", "body": "…", "…": "…" }],
  "has_more": true,
  "next_offset": 100
}
```

— `next_offset` is the `offset` to request for the next page, or `null` on the last page.
`has_more` is a fact the query checked (it fetches one extra row), not a guess from page
fullness, so a caller can tell "exactly one page" from "the first of many" apart. An out-of-range
`limit`/`offset` is a `422` at the door rather than a silently truncated page.

```sh
# with EVERTOLD_DEV_SEED=1 and a journal owned by the signed-in person
curl -b "evertold_session=$EVERTOLD_DEV_SESSION_TOKEN" \
  -H 'content-type: application/json' \
  -d '{"body":"the day we moved house","occurred_start":"1962-04-01"}' \
  http://localhost:8000/api/journals/YOUR_JOURNAL_ID/entries
```

Status codes follow one rule: an entry you cannot **see** is `404` (never `403`, which would
confirm it exists), one you can see but cannot **write** is `403`, and an operation blocked by
the entry's state — editing something in the trash — is `409`.

### Attachments API

Photos and voice recordings on an entry. Every route requires the `evertold_session` cookie
(`401` without it); upload, caption, trash, and restore are **journaler-only** — the same
`403`/`404`/`409` rule above applies. Fetching the bytes is the one read route, and it's open
to anyone who can already see the entry (grant + share + visibility, exactly as for the entry
itself) — a stranger, a revoked Viewer, or a Viewer looking at a trashed attachment all get
`404`.

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/entries/{entry_id}/attachments` | Upload one file (`multipart/form-data`, field `file`; optional `caption`) → `201` |
| `GET` | `/api/attachments/{attachment_id}/blob` | The raw bytes, with `Range` support |
| `PUT` | `/api/attachments/{attachment_id}/caption` | Set or clear (`{"caption": null}`) the caption |
| `POST` | `/api/attachments/{attachment_id}/trash` | Soft-delete (idempotent); the file itself is never touched |
| `POST` | `/api/attachments/{attachment_id}/restore` | Restore from trash (idempotent) |

The file type is decided by sniffing its first bytes on upload, never by the declared
`Content-Type` — an allowlist of photo and audio formats (JPEG, PNG, GIF, WebP, HEIC/HEIF,
plus OGG/MP3/M4A/WAV audio), everything else is `415`. Size is capped by
`EVERTOLD_MAX_ATTACHMENT_BYTES` (enforced while the upload streams, not from a declared
length) and by `EVERTOLD_ATTACHMENT_UPLOADS_PER_HOUR`'s per-session rate limit; either ceiling
answers `413`/`429` before a byte reaches disk. A trashed attachment's file stays on disk —
only the row is tombstoned — so restoring one six months later returns the same photo, not a
broken image.

```sh
# with EVERTOLD_DEV_SEED=1 and an entry owned by the signed-in person
curl -b "evertold_session=$EVERTOLD_DEV_SESSION_TOKEN" \
  -F 'file=@grandma.jpg' -F 'caption=At the lake, 1962' \
  http://localhost:8000/api/entries/YOUR_ENTRY_ID/attachments
# {"id":"…","kind":"photo","mime":"image/jpeg","sha256":"…","size_bytes":482113,"caption":"At the lake, 1962",…}

curl -b "evertold_session=$EVERTOLD_DEV_SESSION_TOKEN" \
  http://localhost:8000/api/attachments/YOUR_ATTACHMENT_ID/blob -o grandma.jpg
```

`GET /api/entries/{entry_id}` now includes an `attachments` array (live ones only, in
display order) — a trashed attachment simply disappears from it, which is what tells a
client mirror the photo is gone; there is no separate tombstone list for attachments.

### Sync API

The two routes an offline device talks to. Both need the `evertold_session` cookie (`401`
without it), and both are `POST` — the cursor and the op batch are request state, not
addressable resources, and a `GET` would be eligible for service-worker caching.

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/sync/pull` | Everything visible to you with `rev > cursor`, plus tombstones |
| `POST` | `/api/sync/push` | Apply a batch of queued client ops, idempotently |

**Pull** takes `{"cursor": 0, "limit": 200}` (`cursor` defaults to `0` = "send me
everything"; `limit` is 1–1000, default 200) and answers:

```json
{
  "entries": [{ "id": "…", "body": "…", "rev": 42, "…": "…" }],
  "prompts": [{ "id": "…", "state": "offered", "rev": 44, "…": "…" }],
  "facts": [{ "id": "…", "role": "self", "birth_year": 1942, "rev": 46, "…": "…" }],
  "entry_tombstones": [{ "id": "…", "rev": 43 }],
  "prompt_tombstones": [{ "id": "…", "rev": 45 }],
  "fact_tombstones": [{ "id": "…", "rev": 47 }],
  "new_cursor": 47,
  "has_more": false
}
```

Entries, prompts and facts share one global `rev` sequence, fetched and merged in rev order
so the cursor can never skew between them and skip a row. Prompts pull
**Journaler-or-author**: a Journaler mirrors every prompt in journals they write, and anybody
else mirrors exactly the questions they themselves asked — never the pile, its ordering, what
was skipped, or a question somebody else asked. That is what lets a Viewer see their own
"waiting / answered" list with no signal. Facts stay **Journaler-only** — a Viewer's `facts`
and their tombstones are always empty.
Unconfirmed life-fact suggestions arrive **live** (not as tombstones) so the Journaler can
review them; the client filters `status === 'confirmed'` before a fact personalizes a prompt,
exactly as the server does.

A **tombstone means "drop this id from your mirror"** — the row was trashed/retired *or* it
is no longer visible to you (the Journaler made an entry private). It carries an id and a
rev, never any content. Entry, prompt, and fact tombstones arrive as three separate lists
(`entry_tombstones`, `prompt_tombstones`, `fact_tombstones`) rather than one tagged list.
Keep pulling with the returned `new_cursor` while `has_more` is true; `new_cursor` never
advances past a row that the limit cut off, so no rev is ever skipped.

**Push** takes a batch of at most 200 ops:

```json
{
  "ops": [
    {
      "op_id": "0197…",
      "entity": "entry",
      "action": "create",
      "entity_id": "0197…",
      "payload": { "journal_id": "…", "body": "written on the train" },
      "base_rev": null
    }
  ]
}
```

- `entity` is `entry`, `prompt`, or `fact`.
- `action` for an `entry` op is one of `create | update | publish | trash | restore |
  set_visibility`; for a `prompt` op it's `create | skip | snooze | reorder | answer |
  retire`; for a `fact` op it's `create | update | trash | restore | confirm` (`suggest` is
  absent — only Viewers suggest, and only Journalers push, so it could never be a legal op
  here). An action illegal for the op's entity (e.g. a `prompt` op with `publish`) comes
  back `rejected`, not a 422 — it must not take the rest of the batch down with it.
- `op_id` is the **idempotency key** and is always client-minted. Every settled op is
  recorded in `sync_op` and the ledger is never purged, so replaying a push after a dropped
  response is a no-op rather than a second memory.
- `entity_id` is a client-minted UUIDv7 — required for `create` too, so a row keeps one
  identity from the first offline keystroke.
- `base_rev` matters **only** for entry `update`; `null` skips the conflict check. Publish,
  trash, restore, visibility, and every prompt verb are idempotent state-sets where a stale
  rev means nothing.
- Answering a prompt is usually implicit: an entry `create` op's payload may carry
  `answered_prompt_id`, and the server flips that prompt to `answered` in the same
  transaction as the entry — no separate op to lose. The explicit `answer` verb stays
  available for belt-and-braces replay.

Each op is applied in its own transaction and gets its own result, so one bad op never rolls
back the ops around it:

| `status` | Meaning | Client action |
|---|---|---|
| `applied` | The op ran; `entry`, `prompt`, or `fact` (matching the op's entity) is the authoritative row | Update the mirror, drop the op |
| `duplicate` | Already applied (replayed `op_id`, or the row already exists) | Drop the op |
| `conflict` | `base_rev` did not match (entry `update` only); `entry` is the untouched winner and `conflict_entry` is your text, saved as a private draft | Drop the op, surface the conflict |
| `rejected` | The op can never succeed (entry trashed, journal not yours, illegal action for the entity, unreadable payload); `detail` carries plain-language copy | Drop the op, log only — never a dialog |

`rejected` is why the outbox cannot wedge: without it, a permanently-invalid op would sit at
the head of the queue retrying forever and block every write behind it.

```sh
# with EVERTOLD_DEV_SEED=1; re-run with the returned new_cursor and all lists come back empty
curl -s -b "evertold_session=$EVERTOLD_DEV_SESSION_TOKEN" \
  -H 'content-type: application/json' \
  -d '{"cursor":0}' \
  http://localhost:8000/api/sync/pull
```

A **tombstone is a hard delete on the client** ("drop this id from your mirror"), so `pull`
issues one only when the row has genuinely left that caller's visibility. A Journaler's own
trashed entry is therefore *not* a tombstone — it comes back as an ordinary entry carrying
`deleted_at`, which is what gives the 30-day restore window something to list. The same row
does reach a Viewer as a tombstone, because for them it really is gone.

### Sync on the client

`frontend/src/lib/sync/` holds the client half:

| Module | Role |
|---|---|
| `db.ts` / `mirror.ts` / `outbox.ts` / `ids.ts` | Dexie mirror, coalescing outbox, client UUIDv7 |
| `api.ts` | The two wire calls |
| `engine.ts` | One cycle = push, then pull until `has_more` is false. Single-flight, engine-wide 1s→60s backoff, triggered by `online`, `visibilitychange`, and every write |
| `entries.ts` | The facade every journaler screen reads and writes through — mirror-first reads, optimistic writes + a queued op |
| `session.ts` | The last server auth answer, persisted so the app boots with no network |
| `status.ts` | The save chip: `hidden \| pending \| local \| shared` |

Journaler screens never call `/api/entries` directly any more; they render from the mirror, so
offline is the same code path rather than a degraded mode. Writes are durable in the outbox
before any network call, which is why the editor has no unsaved-changes prompt: the chip reads
"Saved on this device — will be safe when online", then "Safe ✓" once the push lands — meaning
the write reached the server, not that the entry is now visible to family (that's a separate
audience decision, `publish.confirmShared`/`makeShared`). Being offline is a status, never an
error dialog.

### Search API

One endpoint, for everybody:

| Method | Path | Who | Notes |
|---|---|---|---|
| `GET` | `/api/search?q=` | Any signed-in person | Everything the caller may read that matches `q`, grouped by journal |

`q` is optional and capped at 200 characters (longer is a 422). Blank, whitespace, and
punctuation-only queries return `200` with `groups: []` — an elder mid-keystroke is not a bad
request, and there is no "browse everything" mode hiding behind the search box. There is
deliberately **no `journal_id` parameter**: "every entry I'm allowed to see" crosses journals,
which is what lets a Viewer holding two grants search their whole family at once.

Two candidate passes run first — FTS5 over title+body (`bm25(entry_fts, 10.0, 1.0)`, title
weighted ten to one) and a literal pass seeded from life-fact names, since stemming is
unreliable on people's names — and both produce ids only. A single `visible_entry_filter`
query then decides which of those become results. Drafts are findable by their own writer;
**trash is withheld from everybody, the Journaler included**. Results cap at 50 with a
`truncated` flag rather than paging.

```sh
curl -s -b "evertold_session=$EVERTOLD_DEV_SESSION_TOKEN" \
  'http://localhost:8000/api/search?q=ruth'
```

```jsonc
{
  "query": "ruth",
  "source": "server",          // "device" when the client answers from its Dexie mirror
  "truncated": false,
  "groups": [
    {
      "journal_id": "…", "journal_title": "Mary's journal",
      "journaler_display_name": "Mary",
      "hits": [
        {
          "entry_id": "…", "journal_id": "…",
          "title": "The wedding", "title_marks": [],
          "snippet": { "text": "…we all went to Ruth's wedding…", "marks": [[20, 24]] },
          "matched_names": ["Ruth Ellen"],
          "status": "published",
          "occurred_precision": "year", "occurred_start": "1972-01-01",
          "occurred_end": null, "era_label": null,
          "created_at": "…"
        }
      ]
    }
  ]
}
```

Highlights are half-open `[start, end)` **integer offsets**, never HTML — the client slices
and wraps in `<mark>` itself, so a family member's own prose is never rendered through
`{@html}`. They are counted in **UTF-16 code units**, the unit `String.prototype.slice`
consumes, so a body containing an emoji highlights the same word on the device as on the
server. The `occurred_*` quartet ships raw for the same kind of reason: the fuzzy memory
date ("around 1972") is authored copy and lives in `frontend/src/lib/strings.ts`. Hits carry
no `body`; a result list is not a reading view.

Offline, the same shape comes from `frontend/src/lib/search/` — TypeScript ports of the
highlighter and ranker over the Dexie mirror, tagged `source: "device"`. `runSearch()` asks
the server first and falls back to the mirror on any failure except a 401; device results may
be stale, because revoking a grant changes no entry's `rev`, and `source` is what says so.

Both shells render the same screen. A Viewer gets a **Search** tab (`/search`); a Journaler
gets a **Search** button in the header and a "Look for a story" field on My Journal, both
landing on `/find` — the tab bar is already full, and a sixth tab would reflow the moment a
grant appears. Searching happens when the form is submitted, not while somebody is typing.
Tapping a result opens the reading view with `?q=` on the URL, which marks the same words in
the story itself and scrolls the first one into view; a query that no longer matches leaves
the page where it opened rather than jumping.

### Export API

Two endpoints, for everybody — any signed-in person can download an archive of what they can
see, and nothing more:

| Method | Path | Who | Notes |
|---|---|---|---|
| `GET` | `/api/journals/{journal_id}/export` | Any signed-in person | A `.zip` of that journal, optionally narrowed |
| `GET` | `/api/entries/{entry_id}/export` | Any signed-in person | A `.zip` of one memory, same format |

The Steward's own copy of this lives at `/admin/journals/{id}/export`, plus a personal one at
`/export` (linked from Settings) for the Journaler themselves, and one Print/Save-as-file pair
on every reading screen for a single memory — see [Import API](#import-api) and
[the print keepsake](#the-print-keepsake) below. **A Steward exporting a journal they hold no
`Grant` on gets zero entries**, even though the manifest's `includes_drafts`/`includes_trash`
flags read `true` for them: `visible_entry_filter` has no Steward branch on purpose (drafts and
private entries stay journaler-only), so the admin export screen's "this file includes drafts
and anything in the trash" note is only a promise about those flags, not about what is actually
in `data/entries.json`. There is currently no UI path for a Steward to grant themselves reading
access to someone else's journal.

Query parameters on the journal route (all optional; **any** of them makes the archive a
`selection` rather than a whole `journal` — there is no `scope=` parameter, since a `scope`
string that disagreed with the filters would just be a fourth way to be wrong):

| Parameter | Type | Default | Description |
|---|---|---|---|
| `entry_id` | string, repeatable | — | Export only these entries. Capped at 500 per request (`400` beyond that) |
| `occurred_from` | `YYYY-MM-DD` | — | Only entries whose memory date is on or after this |
| `occurred_to` | `YYYY-MM-DD` | — | Only entries whose memory date is on or before this. Earlier than `occurred_from` is a `400` |
| `era_label` | string ≤200 chars | — | Only entries carrying this era label |

Contents are decided by the same `visible_entry_filter` every other read path uses, so an
archive can never hold an entry its downloader could not have opened on screen — proved
against the phase-2 permission oracle in `backend/tests/test_export_visibility.py`. A
Journaler gets their own drafts and trash; a Viewer gets only what was shared with them; a
Steward can reach any journal but still cannot read drafts or private entries. A journal the
caller has no relationship with answers `404`, the same as one that does not exist.

The download name is `evertold-{journaler-slug}-{YYYY-MM-DD}.zip`, where the slug is the
journaler's display name collapsed to `[a-z0-9-]` — the scrub lives in the archive builder, so
nothing a family typed can reach the `Content-Disposition` header. The response streams from a
temp file that is deleted once the body is sent, including when the client disconnects
mid-download.

```sh
curl -s -b "evertold_session=$EVERTOLD_DEV_SESSION_TOKEN" \
  'http://localhost:8000/api/journals/YOUR_JOURNAL_ID/export' -O -J
unzip -l evertold-mary-2026-08-04.zip
# manifest.json, journal.md, then data/*.json in FK-safe load order
# (journal, people, grants, audiences, audience_members, life_facts, entries, prompts,
# entry_shares, reactions)
```

### Import API

Steward-only, and always a dry-run before it writes anything:

| Method | Path | Who | Notes |
|---|---|---|---|
| `POST` | `/api/admin/import/preview` | Steward | Multipart `file` upload → a plan: per-collection new/updated/identical/conflict counts, a conflicts list (each with a plain-language reason), and one row per archive person with a suggested match/action |
| `POST` | `/api/admin/import/apply` | Steward | Multipart `file` **and** a `decisions` form field (a JSON array, not a JSON body — the request is already multipart for the file) → what actually got written |

Apply always re-reads and re-plans the uploaded bytes itself rather than trusting whatever
`/preview` returned — "the diff the Steward saw is the diff that ran" is a property of the
code, not a promise about it. For each archive person the Steward chooses **map** (this is
someone already here), **create** (add them as new, unclaimed), or **skip** (drop them and
everything only they hold) — with an optional "let them read this journal again" tick that
inserts a grant only when checked, never automatically. A person matched `by_name` (same
display name, different id — the ordinary case restoring onto a fresh instance) always starts
with that tick unticked, even if they already hold an identical grant locally: there is no
signal today that distinguishes "no grant yet" from "already has one" for a name match, only
for an exact id match. Re-submitting the same archive, or re-ticking a grant someone already
holds, is a no-op rather than an error.

A conflicting `entries`/`prompts`/`life_facts` row is never overwritten: the archive's version
is kept as a `private`, `draft` **conflict copy** beside the local one (`journals/service.py`'s
`create_conflict_copy` — the same mechanism the sync engine uses for an offline write race), so
it is reachable by the Journaler alone. This means importing over a *trashed* (not truly
absent) entry never restores it into a Viewer's feed, only into the Journaler's own `/journal`
as a new draft — a genuine fresh-instance restore, where the row is truly gone rather than
merely trashed, is the only case that reproduces the archive's original sharing untouched.

### The print keepsake

Every reading screen — the Journaler's own and a Viewer's — carries two actions below the
story: **Print this memory** (`window.print()`) and **Save this memory as a file** (the
single-entry export above). A `@media print` stylesheet (`frontend/src/routes/layout.css`)
hides everything but the memory itself — the tab bar, the header, and both of those buttons —
and sets the story in a serif, generously-sized typeface with the question that sparked it (if
any) and the memory date as quiet context above the body. Nothing about it needs a server round
trip beyond the one that already loaded the story.

### Installing it (PWA)

Evertold is installable, and on an elder's phone it is meant to be installed rather than
bookmarked. A Home-Screen launch gets its own, far more durable storage counter — iOS clears
ordinary browser storage after about a week of not visiting, and the outbox holds writes the
server has never seen. `/admin/install` is the Steward-facing walkthrough, including the iOS
Add-to-Home-Screen steps Safari gives no API for; it is part of onboarding, not a nice-to-have.

| Piece | Where |
|---|---|
| Web manifest | `frontend/static/manifest.webmanifest` (linked from `src/app.html`) |
| Icons | `frontend/static/icons/` — 192, 512, 512 maskable, plus `apple-touch-icon.png` (iOS ignores the manifest and uses that one). Regenerate with `just icons` |
| Service worker | `frontend/src/service-worker.ts` — SvelteKit registers it automatically |
| Storage persistence | `frontend/src/lib/pwa/storage.ts` — best-effort `navigator.storage.persist()`, never surfaced |
| Update flow | `frontend/src/lib/pwa/update.ts` |

**Caching is two rules.** The shell and Vite's content-hashed build output are precached and
served cache-first under a version-scoped cache name, so staleness is impossible. `/api/*` is
network-first with **no cache fallback at all** — the Dexie mirror is the offline data store,
and a second cached copy of API responses would be a competing source of truth the sync
protocol knows nothing about. A navigation that misses the cache while offline is answered
with the cached shell, which is exactly what the backend's SPA fallback would have said.

**Updates never interrupt writing.** A new service worker never calls `skipWaiting()` on its
own. It waits until the outbox is empty *and* the page is hidden, then the page tells it to
activate — so a new version lands between sessions. There is deliberately no "a new version is
available, reload?" prompt: an elder has no basis on which to answer that question.

### Frontend shape

`frontend/` is a SvelteKit **static SPA** (`adapter-static` with an `index.html` fallback;
SSR and prerendering are both off in `src/routes/+layout.ts`). Elder-first design tokens
from [docs/UX-PRINCIPLES.md](docs/UX-PRINCIPLES.md) — 18px base type, 48px touch targets,
56px primary actions — live as Tailwind v4 `@theme` variables in `src/routes/layout.css`,
so every future screen inherits them. All user-facing copy belongs in `src/lib/strings.ts`.

Unit tests run under three Vitest projects (`frontend/vite.config.ts`), and a file's name is
what routes it:

| Project | Environment | Picks up |
|---|---|---|
| `server` | node | `src/**/*.test.ts`, minus the two below — pure logic, including the template engine |
| `idb` | node + `fake-indexeddb` | `src/lib/sync/**/*.test.ts` — the mirror and outbox |
| `client` | jsdom | `src/**/*.svelte.test.ts` — anything that mounts a component |

`just test-web` runs all three.

**The template engine exists in both stacks.** `src/lib/prompts/` is a literal translation of
`backend/src/evertold/prompts/`, so the question composer can preview a personalized question
with no connection. One golden fixture, `shared/template-cases.json`, is executed by both
sides — `template.conformance.test.ts` here and `tests/test_template_conformance.py` there.
When the grammar changes, edit the fixture first and make both suites pass; never "fix" one
engine to agree with the other.

### Steward screens

The Steward does everything from the browser; no one else sees these pages.

| Route | What it is for |
|---|---|
| `/setup` | First run only. Asks for the setup code (from `docker compose logs app`), names the Steward and sets their password, then signs them in. Once an instance is set up this route is gone — `/` sends a signed-out visitor to `/login`. |
| `/login` | Steward password sign-in. The only login screen in the product. |
| `/join` | Where a claim link lands. Never redirected away from, in any auth state. |
| `/admin` | Everyone in the family: role, journal, device count, link state. Add a Journaler or a Viewer from here. Removed people are tucked in a "People you took out" disclosure at the foot of the page. |
| `/admin/people/[id]` | One person: issue or re-issue their link, see or revoke their devices, and take them out of the family (or put them back if already removed). |
| `/admin/audiences` | Groups, and who sees new stories by default. |
| `/admin/journals/[id]/prompts` | One journal's questions and cadence: the whole pile in every state, a box to add your own, up/down and Retire on the ones the family wrote, and how often to ask. Reached from that person's page. |
| `/admin/journals/[id]/facts` | One journal's life details, and the inbox for a Viewer's suggestions. Confirm or Decline a suggestion; add, change, or remove the confirmed ones. Also reached from that person's page. |
| `/admin/journals/[id]/export` | Download one journal's archive, with the optional year-range/era filter. Reached from that journaler's row on `/admin`. |
| `/admin/import` | Upload an archive, review the plan (counts, conflicts, one row per archive person), then apply it. |
| `/admin/install` | How to put Evertold on the elder's phone, per platform. Written as instructions to give, not to follow. |

**Life details and suggestions.** A journal's life facts — birth year, hometown, spouse,
siblings, children — are what every personalized question is built from, so the panel groups
them exactly the way the engine addresses them: the two single-holder roles (`self`,
`hometown`) first, then one section per relation. A Viewer's proposal arrives as a
**suggestion** and sits in its own section at the top, doing nothing: it is excluded from
every render until a Steward confirms it. Declining is a soft delete into the same 30-day
trash as everything else, and the screen says so before the tap. Removing a confirmed fact
takes two taps with the consequence spelled out in between, because this writes into somebody
else's journal.

**Writing a question that fills itself in.** Both question boxes (the Steward's above and the
Journaler's `/questions`) share one composer. Chips above the box insert a variable in the
writer's words — "their name", "where they grew up", "for each of their brothers and
sisters…" — and a preview underneath shows the *finished* question as it types, so nobody has
to picture what `{hometown}` will turn into. A collection chip is hidden, not disabled, when
the journal has nobody in that group. Type a `{each …}` template and the preview lists every
concrete question and the button names the count ("Add all 4 questions"), so four questions
are never queued by someone who believed they were adding one. The preview is computed
locally and needs no connection; **queueing** a fan-out does, and the button says so plainly
while offline rather than failing after the tap.

**Handing over a link.** Create the person on `/admin`; the next screen shows their claim
URL and a QR code **once**. Copy it, or let them scan it. There is no way to see it again —
if it is lost, re-issue, which invalidates the previous one. Until MVP phase 11 adds email,
links are delivered by hand (text, chat, or a phone held up to a QR code).

**Revoking a device.** Open `/admin/people/[id]`, find the device row, and revoke it. The
effect is immediate: the next thing that device does lands it on `/login`, which — since
only a Steward has a password — means it is simply out. Getting back in takes a new link.

**Groups** (`Audience` in the code; the screens say "group") decide who can read new
stories. Each group holds people who already have access to that journal, and one group per
journal is the **standing default**: the group a story reaches when it is published without
choosing anyone. A journal with no default is a real state, and the screen says so plainly —
until a default is chosen, published stories stay visible to the Journaler alone. Groups can
be renamed and re-membered but never deleted; see the note under
[Steward admin API](#steward-admin-api).

### Journaler screens

The Journaler lives inside the `(journaler)` route group — one shared shell (word-labelled
bottom tab bar, a settings sheet, and the "Need help? Call ⟨Steward⟩" footer from
[`/api/auth/help-contact`](#accounts-and-sessions)) that every writing screen inherits. A
signed-in person who lands on `/` is routed by `decideLandingRoute`: a Steward to `/admin`,
someone who writes a journal to `/home`, someone who can read a journal they do not write to
`/feed`, and a person with neither — created but not yet given anything to see — is left on
`/`. That decision is re-made whenever someone arrives at `/`, not only on first load —
claiming a link ends there, and at first load the claimer was still signed out.

| Route | What it is for |
|---|---|
| `/home` | The Journaler's landing screen: a greeting, today's question with one tap to answer it, and one big "Write something" action. With no connection the greeting is dropped rather than the screen — the question card and the writing action still work. |
| `/write` | The editor. Resumes the most recently worked-on unfinished story, if there is one, with a dismissible banner explaining why; `/write?new=1` always opens a blank story instead. `?prompt=<id>` opens (or resumes) it as the answer to that question, which is shown above the title and links the entry to it. |
| `/entries/[id]/edit` | The same editor, opened on a story already written. |
| `/questions` | My questions: everything still waiting to be asked, where each came from, and a box to write your own. Read straight from the local mirror — questions *and* life facts — so the list, the variable chips, and the live preview all work offline. |
| `/journal` | My Journal: every story newest-written first, each with its badge. `?view=trash` shows the trash instead. |
| `/entries/[id]` | One story, read as written — paragraph breaks intact — with the way to change it, and, well away from it, the way to move it to the trash. |
| `/about` | About you: five gentle questions about the writer's own life, one card at a time, and a read-back of what is already known. Reached from the settings sheet, not the tab bar. Fully offline — answers go to the mirror and the outbox before any network call. |
| `/export` | Download my journal: one primary action, plus an optional year-range/era filter. Reached from the settings sheet. |

**About you.** The questions that get asked are only as good as what the app knows, so the
writer can fill that in themselves: *When were you born? Where did you grow up? Who did you
marry? Who are your brothers and sisters? Who are your children?* One question is on screen at
a time with Back and Next, siblings and children grow by "Add another", and progress reads
"Question 2 of 5" rather than a bar. Every card is skippable — a missing fact is the case the
template engine was built to degrade through — and nothing is ever removed from here: taking
somebody out of the journal is the Steward's action, with a confirm step. Answers autosave on
blur and on Next, so there is no Save button and no unsaved-changes dialog. It lives in the
settings sheet rather than as a fifth bottom tab: the tab bar is the elder's whole map of the
app, and this is somewhere they visit once, not somewhere they live.

**Larger text.** The settings sheet holds a Normal/Larger text-size toggle. The choice is
stored in `localStorage` (never server-side — it belongs to the device someone reads on) and
applied by toggling one `data-text-size="xl"` attribute on `<html>`, which rescales the whole
rem-based type scale. It takes effect instantly and survives a reload with no network round
trip. The sheet is also the only way into the trash.

**Writing and autosave.** There is no Save button and no unsaved-changes dialog, anywhere.
Typing starts a short quiet period; when it elapses the story is written to the server, and a
small chip says "Saving…" and then "Saved". It also saves when a field loses focus, when the
screen is navigated away from, and when the app is switched away from on a phone. The story is
mirrored to `localStorage` **before** each request goes out, so a save that never lands is
recovered on the next load rather than lost. A failed save says so quietly and keeps trying —
it never interrupts with a dialog. The first keystroke (not opening the screen) is what creates
the story, so opening a genuinely blank `/write` and backing out leaves nothing behind. Coming
back to `/write` while a draft is unfinished resumes it instead of starting another one — the
"Start a new story instead" link stays on screen for as long as a draft is resumed, so Write
can still mean a blank page even after the banner explaining the resume has been dismissed for
good.

**When did this happen?** A memory rarely comes with a date attached, so the editor asks in
five ways and accepts any of them: *I'm not sure* (the default), a particular day, a year,
between two years, or a time in my life. The last one offers decade shortcuts today and real
life stages once birth year is known in a later phase. Two years entered backwards are simply
swapped. Nothing here can ever block a save.

**Saving and who can read it.** "Save" publishes the story to whoever the journal's standing
group is, and says so in plain words: *"Saved. Your family can read this."* One control under
that message flips it — *Keep this private* / *Let my family read this* — and a second, quieter
link opens the full picker (everyone, only me, or only the people I pick). Picking nobody is
never saved as "shared with nobody": it falls back to private and says why.

**Nothing is ever deleted.** A story is moved to the trash from its read view, deliberately far
from the button that opens it for editing, and with no confirmation dialog — the trash *is* the
undo, and it holds for 30 days. Restoring returns the story byte-for-byte.

**The question loop.** Home shows one question at a time — never a list to get through — with
*Answer it* as the primary action and *Skip*, *Save for later*, and *A different question,
please* under it. Answering opens the editor with the question above the title and links the
resulting story to it; the server marks the question answered in the same transaction as the
story is created, so a question is never asked twice because a network call was lost. Whatever
is still waiting lives on `/questions`, where each one says whether it came from the questions
library or from the family, and where the writer can add their own. That composer writes
through the same offline outbox everything else does — a question written on a train is on the
list immediately and reaches the server later. Drawing from the reservoir is server-only (the
rotation is a server decision, and the client has no reservoir); questions themselves sync to
the Journaler like entries do, which is what makes `/questions` work with no connection.

**Curating the questions (Steward).** The elder never manages their own pile. A Steward opens
that person's page → *Questions & cadence*, where they see everything in every state, add
questions of their own, move the family's questions up and down, retire one to the 30-day
trash (two taps, with the consequence spelled out in between), and set how often to ask. Their
writes go by admin REST rather than the sync outbox: the outbox pushes as whoever is signed in,
and the sync push path is journaler-only by design, so a Steward writing into someone else's
journal has to travel a route that has already proved they are the Steward.

**Proving all of it.** `.svelte` components have no unit harness in this project, so the
guarantees that only exist in a browser are covered by Playwright across both a desktop and an
iPhone viewport: autosave surviving a reload, navigating away mid-sentence without a prompt and
without losing text, publish and the private override committing server-side, and trash →
restore returning an identical body. `frontend/e2e/a11y.spec.ts` runs axe-core over ten screen
states and fails on any serious or critical violation, and checks the two rules axe cannot —
every bottom tab at least 48px tall, and the editor's type at least 16px so iOS Safari does not
zoom the viewport when the writer taps into it.

### Viewer screens

The family reads inside the `(viewer)` route group. It binds to exactly the same elder-first
rules as the Journaler's shell — siblings and spouses are often elderly too — so it is the same
shape: word-labelled bottom tabs, ≥48px targets, the same "Need help? Call ⟨Steward⟩" footer,
and the same Larger-text preference.

| Route | What it is for |
|---|---|
| `/feed` | Home: what the family has written, newest first, as sentences ("Mary wrote: The wedding") rather than rows. Unread ones carry a **New** chip and the heading carries the count. |
| `/journals/[id]` | One person's journal end to end, each story with its memory date. |
| `/read/[id]` | One story, read as written — paragraph breaks intact — with the question that sparked it as quiet context above the title. Its one action is asking a follow-up, in place: tap **Ask ⟨name⟩ about this**, type, Send — no navigation. Also carries the print keepsake's Print/Save-as-file actions (see [The print keepsake](#the-print-keepsake)). |
| `/ask` | Ask a question, free-standing or about one story (`?about=<entry id>`), above **Questions you have asked** — each with what became of it, and a link to the answer when there is one to read. |

Every screen in the group carries the **What is new** bell in its header: the questions this
person asked that have since been answered *and are still readable by them*. It is online-only
and uncached on purpose — a notification is a claim that something is readable right now, and
the server re-checks that on every call, so caching it would be caching a permission decision.
With no signal it renders as a bell with no badge: never a zero (which would be a claim) and
never an error (which would be a dialog about something nobody can act on).

**An answer the asker may not read is never mentioned to them.** The mirror knows a question's
state; only the server knows whether the answering entry is readable, so an answered question
with no server-resolved answer renders as answered *with nothing to open* — no title, no link,
no hint that an entry exists. The same shape covers three cases at once: offline, an answer
written privately, and access revoked after the fact.

**Every read comes from the mirror, never from a feed endpoint.** `/api/sync/pull` already
delivers exactly the entries a Viewer may see, so Home is a Dexie query plus a sort — which
means offline is the same code path rather than a degraded mode, and there is exactly one
visibility predicate in the product and it lives on the server. A Viewer's own journal, if they
also write one, is left out of the feed: a line telling somebody what *they* wrote last Tuesday
is noise.

**"New" is one number, not a list.** `rev` is a single monotonic server counter, so a watermark
of "everything at or below this rev has been seen" answers the whole question. It is stored per
device in the mirror's `meta` table and survives a mirror wipe — a re-pull rebuilds the entries,
and re-announcing three months of family writing as new would be worse than useless.

**Whose journal.** A Viewer who reads two journals gets a labelled switcher in the header and
the Journal tab follows it; a Viewer who reads one gets no control at all, because a picker with
one option is still something to think about. The choice is remembered on the device so the tab
does not rename itself between visits.

**Settings in the Viewer shell.** Viewers now reach the same `SettingsSheet` component as
Journalers: a gear icon in the header opens the sheet where a Viewer sets their email address
and toggles nudge/digest/answered-notice/asked-notice delivery — the only place a Viewer touches
their own preferences. The same component means Viewers inherit the Larger-text toggle and the
design, so it is one familiar place whatever they write or read.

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
Node and the backend venv in a builder stage (which alone has `git`, for git-sourced deps
like `genekit`), then copies both into a `uv`-managed Python image that serves the API and those
static files; [`docker-compose.yml`](docker-compose.yml) mounts `./data` for the SQLite
database and, under it, `data/attachments/` for uploaded photos and voice recordings — no
separate volume, so it rides the same restic snapshot with no extra ops step (Litestream does
not cover it; see [`docs/ops/BACKUPS.md`](docs/ops/BACKUPS.md)). On boot the entrypoint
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
snapshots off the NAS). Full first-time setup lives in
[`docs/ops/DEPLOY.md`](docs/ops/DEPLOY.md); the two backup sidecars — what they protect
against, the one-time desktop `rest-server` setup, retention policy, and the status-JSON
contract phase 5's Steward screen reads — are in
[`docs/ops/BACKUPS.md`](docs/ops/BACKUPS.md). The optional voice-transcription worker
(`COMPOSE_PROFILES=transcribe`, or a desktop GPU run) is covered in
[`docs/ops/TRANSCRIPTION.md`](docs/ops/TRANSCRIPTION.md).

| Variable | Required | Default | Description |
|---|---|---|---|
| `CLOUDFLARE_TUNNEL_TOKEN` | required (prod) | — | Cloudflare Tunnel connector token. The sole ingress in production; compose refuses to start without it. |
| `EVERTOLD_TRUSTED_PROXY` | optional | `off` | `off` / `cloudflare` / `forwarded`. Keep `off` in `.env`. `docker-compose.prod.yml` forces `cloudflare` for the app itself (tunnel-only shape, where `CF-Connecting-IP` can't be forged). `forwarded` is for your own reverse proxy. Never set anything but `off` where a port is published directly. Legacy `0`/`1` still work. See `docs/ops/HARDENING.md`. |
| `EVERTOLD_TRUSTED_PROXY_HOPS` | optional | `1` | `forwarded` mode only: how many proxies you run between the internet and the app, counted from the right of `X-Forwarded-For` (1–5). |
| `EVERTOLD_DEV_BIND` | optional | `127.0.0.1` | Compose-only. Host address the dev override publishes port 8081 on; `0.0.0.0` opts in to LAN/phone testing. Unused by the app and by production. |
| `LITESTREAM_REPLICA_PATH` | required (prod) | — | Host path of the **second** NAS volume Litestream continuously replicates to. Must be a genuinely different physical volume/share than `./data`. |
| `RESTIC_REPOSITORY` | required (prod) | — | restic repository URL for the nightly off-site snapshot, e.g. `rest:http://evertold:CHANGE-ME@desktop.lan:8000/evertold/` (user/password from the desktop's `.htpasswd`). See `docs/ops/BACKUPS.md` for the one-time desktop setup and the Backblaze B2 swap. |
| `RESTIC_REPOSITORY_LABEL` | optional | `desktop` | Free-text label shown on the Steward's backup screen. |
| `RESTIC_PASSWORD_FILE` | required (prod) | — | Host path to a file containing only the restic repository password — a file, not an env var, so it never appears in `docker inspect`. **Not recoverable if lost**; back it up off the NAS. |

## How the build works

Each file in `plans/mvp/` is one phase prompt. In order:

1. Open the next `phase-NN-*.md`, paste its prompt into `/plan-feature`.
2. Run `/implement-plan` on the produced plan.
3. Commit, archive the phase file to `plans/complete/mvp/`, continue.

`/implement-queue` automates the whole sequence. Thirteen phases take the project from empty
repo to a deployed, backed-up family instance; the MVP milestone (grandma writes, family
reads) lands at phase 8.
