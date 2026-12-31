# Configuration

The app's settings use the `EVERTOLD_` prefix. `just demo` adds no variables of its own; it sets `EVERTOLD_PUBLIC_BASE_URL` for you (see [Demo environment](DEVELOPMENT.md#demo-environment)).

Settings are environment variables. With Docker Compose you put them in `.env` (copy `.env.example` and edit it). The app reads the `EVERTOLD_*` ones, the optional transcription worker reads its own, and compose reads the deploy ones. Each is listed once below.

A true/false setting takes `1` or `0` (`true` and `false` also work). A value outside its allowed range, or one that contradicts another, is refused when the app boots. The error names the variable.

## The settings most installs change

- [`EVERTOLD_PUBLIC_BASE_URL`](#core-and-storage): the address your family types. Claim links and QR codes are built from it.
- [`EVERTOLD_COOKIE_SECURE`](#sessions-and-sign-in): leave it `1` for anything reached over https. Set `0` only for plain-http local testing.
- [`EVERTOLD_INSTANCE_TIMEZONE`](#core-and-storage): your family's timezone, so the weekly digest arrives at a sensible hour.
- [`EVERTOLD_SMTP_*` and `EVERTOLD_MAIL_FROM`](#email): only if you want email. Everything works without it.
- [`CLOUDFLARE_TUNNEL_TOKEN`](#deploy-and-compose): required for the production compose file.
- The backup trio, [`LITESTREAM_REPLICA_PATH`, `RESTIC_REPOSITORY` and `RESTIC_PASSWORD_FILE`](#deploy-and-compose): required for production.
- [`EVERTOLD_SOURCE_URL`](#core-and-storage): set it to your fork if you run a modified copy (AGPL-3.0 §13).

## Core and storage

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `EVERTOLD_DATA_DIR` | optional | `data` | Directory holding `evertold.db` and its WAL files. Relative to the working directory; the container sets `/data`. |
| `EVERTOLD_STATIC_DIR` | optional | unset | Directory of the built SPA (`frontend/build`) that the API serves in production. Unset, blank, or not a directory → the app serves the API only. |
| `EVERTOLD_ATTACHMENTS_DIR` | optional | `<data_dir>/attachments` | Where attachment blobs (photos, voice recordings) live, content-addressed by sha256. Rides the same NAS bind mount and restic snapshot as the database with no ops change — but Litestream does **not** cover this path, only the SQLite file; see `docs/ops/BACKUPS.md`. |
| `EVERTOLD_CHECKPOINT_DIR` | optional | `<data_dir>/checkpoints` | Where named test-state checkpoints live. Defaults to a folder inside the data directory, so the final rename is atomic and the files ride the same bind mount. Blank means unset. |
| `EVERTOLD_PUBLIC_BASE_URL` | optional | `http://localhost:8000` | Absolute public origin used to build claim links and their QR codes. The default is the API's own origin (correct behind `serve-prod`/the Cloudflare Tunnel, where there's one origin); `just dev-api` overrides it to `http://localhost:5173` since claim links must point at the Vite dev server, not the API port. |
| `EVERTOLD_SOURCE_URL` | optional | `https://github.com/TheGeneCode/EverTold` | Source link on the About screen (AGPL-3.0 §13). Set it to your fork's source if you run modified code. Blank or non-http(s) is refused at boot. |
| `EVERTOLD_INSTANCE_TIMEZONE` | optional | `UTC` | IANA timezone name (for example `America/Chicago`) for the weekly digest clock. One household clock for everyone. An unknown name is refused at boot. |
| `EVERTOLD_LOG_LEVEL` | optional | `INFO` | One of `DEBUG`/`INFO`/`WARNING`/`ERROR`/`CRITICAL`. An unrecognised value is refused at boot. Every log line is redacted for tokens/secrets/passwords and access-log query strings are dropped wholesale — see `docs/ops/HARDENING.md`. |
| `EVERTOLD_SETUP_CODE` | optional | minted | First-run setup code `/api/auth/bootstrap` requires. Unset or blank: Evertold mints one into the data dir and logs it on every boot until a Steward exists. |
| `EVERTOLD_PURGE_ENABLED` | optional | `0` | Allows `purge_expired_trash` to hard-delete entries past the retention window. **Off in v1, and nothing schedules the job** — this is the single irreversible operation in the app. |
| `EVERTOLD_PURGE_RETENTION_DAYS` | optional | `30` | How long trashed entries survive before that job would consider them expired. |
| `EVERTOLD_PRE_MIGRATION_DIRNAME` | optional | `pre-migration` | Folder inside the data directory where database copies made before a migration are kept. |
| `EVERTOLD_PRE_MIGRATION_KEEP` | optional | `10` | How many pre-migration copies to keep (1–100). Each is a full copy of the database, so this bounds disk use. |

## Sessions and sign-in

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `EVERTOLD_SESSION_TTL_DAYS` | optional | `396` | Session window for everyone who is not a Steward (~13 months). A session is live while `last_seen_at + window > now`. |
| `EVERTOLD_STEWARD_SESSION_TTL_DAYS` | optional | `30` | The shorter window for a Steward, who can always re-enter a password. |
| `EVERTOLD_SESSION_TOUCH_INTERVAL_MINUTES` | optional | `60` | `last_seen_at` is only rewritten once it is older than this, so sliding renewal costs about one write per device per interval instead of one per request. |
| `EVERTOLD_DEVICE_KEY_TTL_DAYS` | optional | `730` | How long an idle browser stays recognisable (1–3650). Every sign-in refreshes it, so a browser in use never ages out. |
| `EVERTOLD_LINK_TOKEN_TTL_DAYS` | optional | `14` | How long an unused claim or invite link stays valid. |
| `EVERTOLD_COOKIE_SECURE` | optional | `1` | Sets the `Secure` flag on the session cookie. Turn off **only** for plain-http local development; browsers drop `Secure` cookies on an http origin. |
| `EVERTOLD_SESSION_COOKIE_NAME` | optional | `evertold_session` | Name of the session cookie. |
| `EVERTOLD_DEVICE_COOKIE_NAME` | optional | `evertold_device` | Name of the cookie that keeps a browser recognisable. Signing out does not clear it, on purpose. |

## Rate limits

Counters live in the app process and reset on restart.

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `EVERTOLD_LOGIN_ATTEMPTS_PER_HOUR` | optional | `10` | Fixed-window limit on login and bootstrap attempts per client address. Counters are in-process and reset on restart. |
| `EVERTOLD_LOGIN_FAILURES_PER_ACCOUNT_PER_HOUR` | optional | `20` | Wrong passwords for one Steward name, from any address, before further attempts are refused (1–1000). Correct passwords never count. |
| `EVERTOLD_CLAIM_ATTEMPTS_PER_HOUR` | optional | `10` | The same limit for redeeming claim links. |
| `EVERTOLD_PASSWORD_RESET_ATTEMPTS_PER_HOUR` | optional | `10` | The same limit for `/auth/forgot` and `/auth/reset`, each on its own bucket. |
| `EVERTOLD_UNSUBSCRIBE_ATTEMPTS_PER_HOUR` | optional | `30` | Limit on unsubscribe-link requests per client address (1–1000). Higher than login on purpose: a mail client that prefetches links must not lock someone out of turning their own email off. |
| `EVERTOLD_SYNC_ATTEMPTS_PER_MINUTE` | optional | `120` | Fixed-window limit on `/api/sync/pull` and `/api/sync/push`, bucketed per device session (falling back to client address when unauthenticated) rather than per address — a whole household behind one NAT must never throttle itself. |
| `EVERTOLD_SEARCH_ATTEMPTS_PER_MINUTE` | optional | `60` | The same per-session limit for `/api/search`. |
| `EVERTOLD_ATTACHMENT_UPLOADS_PER_HOUR` | optional | `200` | Fixed-window limit on `POST /api/entries/{id}/attachments`, bucketed per device session like sync and search. A disk-fill guard rather than an abuse ceiling — generous enough that scanning a shoebox of photographs in one sitting never trips it. |

## Security and proxies

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `EVERTOLD_TRUSTED_PROXY` | optional | `off` | `off` / `cloudflare` / `forwarded`. Keep `off` in `.env`. The ingress overlay forces the right value for the app itself: `docker-compose.cloudflare.yml` forces `cloudflare` (tunnel-only shape, where `CF-Connecting-IP` can't be forged), and `docker-compose.tailscale.yml` and `docker-compose.proxy.yml` force `forwarded`, for a reverse proxy in front. Never set anything but `off` where a port is published directly. Legacy `0`/`1` still work. See `docs/ops/HARDENING.md`. |
| `EVERTOLD_TRUSTED_PROXY_HOPS` | optional | `1` | `forwarded` mode only: how many proxies you run between the internet and the app, counted from the right of `X-Forwarded-For` (1–5). |
| `EVERTOLD_HSTS_MAX_AGE_SECONDS` | optional | `31536000` (1 year) | HSTS `max-age` in seconds (0–63072000). `0` omits the header. Sent only when `EVERTOLD_COOKIE_SECURE=1`, so plain-http local development cannot poison a browser. |
| `EVERTOLD_CSP_REPORT_ONLY` | optional | `0` | Send the Content-Security-Policy as report-only instead of enforcing it. A debugging escape hatch. Never use it in production; boot warns when it is on. |
| `EVERTOLD_MAX_REQUEST_BYTES` | optional | `1048576` (1 MiB) | Ceiling on any request body (1024–1073741824). Larger requests are rejected before the route runs. |
| `EVERTOLD_MAX_UPLOAD_BYTES` | optional | `104857600` (100 MiB) | Higher ceiling for the import archive upload only, under `/api/imports` (1024–4294967296). |
| `EVERTOLD_MAX_ATTACHMENT_BYTES` | optional | `33554432` (32 MiB) | Per-file ceiling for one attachment upload, enforced while the upload streams (not from a declared length). Its own setting, separate from `EVERTOLD_MAX_UPLOAD_BYTES` (a whole family's import archive) and the default request-body ceiling — 32 MiB holds a high-resolution photo scan or several minutes of compressed audio. |

## Scheduled jobs

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `EVERTOLD_CADENCE_ENABLED` | optional | `1` | Runs the APScheduler job that surfaces "Today's question" on each journal's own schedule. Set to `0` to disable the background thread entirely; on-demand "give me a question" keeps working either way. The test suite forces it off. |
| `EVERTOLD_CADENCE_TICK_MINUTES` | optional | `15` | How often that job wakes up (1–1440). It is a sweep, not an alarm clock: each wake checks every journal against its own cadence and timezone, so this only bounds how late a question can be. |
| `EVERTOLD_DB_OPTIMIZE_ENABLED` | optional | `1` | Keeps SQLite's query planner statistics current with `PRAGMA optimize`. `0` turns the maintenance tick off entirely; every screen and flow still works, queries just get planned from guesses as the journal grows. The test suite forces it off. |
| `EVERTOLD_DB_OPTIMIZE_TICK_HOURS` | optional | `24` | How often that tick runs (1–168 hours). SQLite suggests once per day or once per hour for a long-lived connection; the pragma is idempotent, so a tighter interval only costs a cheap no-op. |
| `EVERTOLD_DIGEST_ENABLED` | optional | `1` | Turns the weekly digest email on or off. |
| `EVERTOLD_DIGEST_WEEKDAY` | optional | `6` | Day the digest goes out, Monday `0` to Sunday `6`. |
| `EVERTOLD_DIGEST_HOUR` | optional | `8` | Hour of that day (0–23, instance timezone). |
| `EVERTOLD_DIGEST_MAX_ITEMS` | optional | `25` | Most items one digest lists, newest first (1–200). |
| `EVERTOLD_DIGEST_TICK_MINUTES` | optional | `60` | How often the digest job wakes (1–1440). It checks the clock itself and sends at most once per ISO week, so a tighter value only costs a cheap query. |

## Email

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `EVERTOLD_MAIL_ENABLED` | optional | `1` | Master switch for all outbound email. `0` means nothing is ever enqueued or sent; every screen and flow still works. The test suite forces it off. |
| `EVERTOLD_SMTP_HOST` | optional | unset | Provider-agnostic SMTP relay host. Leave unset (and `EVERTOLD_DEV_MAILBOX=0`) to run with no email transport at all — `enqueue()` becomes a no-op rather than accumulating a backlog. |
| `EVERTOLD_SMTP_PORT` | optional | `587` | SMTP relay port. |
| `EVERTOLD_SMTP_USERNAME` / `EVERTOLD_SMTP_PASSWORD` | optional | unset | Relay credentials, if the relay requires auth. |
| `EVERTOLD_SMTP_USE_TLS` | optional | `1` | STARTTLS on an already-open connection (port 587). Mutually exclusive with `EVERTOLD_SMTP_USE_SSL`. |
| `EVERTOLD_SMTP_USE_SSL` | optional | `0` | Implicit TLS from the first byte (port 465). Setting both this and `EVERTOLD_SMTP_USE_TLS` is refused at boot. |
| `EVERTOLD_SMTP_TIMEOUT_SECONDS` | optional | `15` | Socket timeout for the SMTP connection. |
| `EVERTOLD_MAIL_FROM` / `EVERTOLD_MAIL_FROM_NAME` | optional | `evertold@localhost` / `Evertold` | The envelope address and display name family members see and may reply to. |
| `EVERTOLD_EMAIL_TICK_MINUTES` | optional | `5` | How often the outbox worker wakes (1–1440). Unlike the cadence job it does **not** run at boot, so a restart cannot flush a backlog before an operator can intervene. |
| `EVERTOLD_EMAIL_MAX_ATTEMPTS` | optional | `5` | Attempts include the first try. Past this a job becomes a dead letter, visible to the Steward in admin, and is never retried automatically. |
| `EVERTOLD_EMAIL_BACKOFF_BASE_MINUTES` | optional | `5` | Exponential backoff base: attempt N waits `base * 2^(N-1)` minutes, capped at 24 hours. |
| `EVERTOLD_EMAIL_BATCH_SIZE` | optional | `20` | How many jobs one worker tick will attempt. |

Email is optional for every person and optional for the instance as a whole — no address is
ever required, and every screen and flow works with mail off. Leave `EVERTOLD_SMTP_HOST`
unset (and `EVERTOLD_DEV_MAILBOX=0`) to run with no email at all: `mail.queue.enqueue()`
becomes a logged no-op instead of accumulating a backlog. A message that fails to send
retries with exponential backoff and, past `EVERTOLD_EMAIL_MAX_ATTEMPTS`, becomes a dead
letter — visible (and revivable) from the Steward's admin screen.

Three messages are queued automatically today: a **nudge** when the cadence tick surfaces a
fresh question (one per question, ever), an **answered notice** to the family member whose
question an entry answers, and an **asked notice** ("Ruth has a question for you") to the
journal's writer the moment a family member asks one. All three are opt-out per person, and
all three are queued as ids only — the words are assembled when the worker sends, re-reading
the rows and re-applying the visibility (or "still waiting") rule, so an entry made private, or
a question already answered, after it was queued is silently never mailed. A Viewer sets their email and toggles nudge/digest/answered-notice/asked-
notice in Settings (same `SettingsSheet` both shells share), a signed-out arrival opening an
email deep link with a dead session lands on `/needs-link` rather than a password screen, and
every unsubscribe link works at `/unsubscribe` with no login at all.

## Backup status screen

These only change when the Steward's screen warns. The backups themselves are set up in [docs/ops/BACKUPS.md](ops/BACKUPS.md).

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `EVERTOLD_BACKUP_LITESTREAM_STALE_MINUTES` | optional | `60` | How old the Litestream replica may get before the Steward's backup screen calls it late (5–10080). |
| `EVERTOLD_BACKUP_RESTIC_STALE_HOURS` | optional | `36` | How old the last restic snapshot may get before the screen warns (1–720). 36 tolerates one missed day. |

## Voice transcription

Optional. Setup is in [docs/ops/TRANSCRIPTION.md](ops/TRANSCRIPTION.md). The first three rows are read by the app. The rest are read by the worker (or by compose, for `COMPOSE_PROFILES`). On a home PC you do not set the worker's variables by hand: the installer saves them in `settings.json` (the token in its own file).

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `EVERTOLD_TRANSCRIBER_TOKEN` | optional | unset | Shared secret for the voice-transcription worker, at least 32 characters. Generate one with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Blank means this server does not transcribe; recording still works. The worker reads the same name. |
| `EVERTOLD_TRANSCRIPTION_LEASE_MINUTES` | optional | `60` | How long a worker may hold one recording before it is offered to another (5–1440). Must outlast one honest job. |
| `EVERTOLD_TRANSCRIPTION_MAX_ATTEMPTS` | optional | `3` | Attempts before a recording is marked failed instead of retried (1–10). |
| `EVERTOLD_TRANSCRIBER_URL` | required (worker) | — | Worker only. Base URL of your Evertold server, for example `https://evertold.example.org`. Plain http triggers a warning because the token and recordings would cross the network unencrypted. |
| `WHISPER_MODEL` | optional | `small` | Worker only. Whisper model: `tiny`, `base`, `small`, `medium` or `large-v3`. Compose also bakes it into the worker image at build time. |
| `WHISPER_MODEL_DIR` | optional | unset | Worker only. Local folder to load the model from instead of downloading it. The home-PC installer sets it. |
| `WHISPER_DEVICE` | optional | `cpu` | Worker only. `cpu`, `cuda` or `auto`. |
| `WHISPER_COMPUTE_TYPE` | optional | `int8` | Worker only. Numeric precision, for example `int8`, `int8_float16` (what the home-PC installer picks on most cards) or `float16`. |
| `WHISPER_CPU_THREADS` | optional | `2` in `.env.example` (`0` if unset in the worker) | Worker only. CPU threads it may use. Keep it below your server's core count so the app stays responsive. `0` means the library default. |
| `WHISPER_LANGUAGE` | optional | `en` | Worker only. Spoken language code. Set it blank to auto-detect. |
| `TRANSCRIBER_IDLE_SECONDS` | optional | `30` | Worker only. How long it waits between checks when there is no recording to transcribe. |
| `TRANSCRIBER_BUSY_PERCENT` | optional | `15` | Worker on a home PC only. How busy the graphics card may be, in percent, before the worker waits. Raise it if the worker always says the card is busy. |
| `COMPOSE_PROFILES` | optional | blank | Set to `transcribe` to run the transcription worker alongside the app. Needs `EVERTOLD_TRANSCRIBER_TOKEN`. |

## Deploy and compose

Read by `docker compose`, not by the app. Full first-time setup is in [docs/ops/DEPLOY.md](ops/DEPLOY.md).

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `CLOUDFLARE_TUNNEL_TOKEN` | required (cloudflare) | — | Cloudflare Tunnel connector token. The Cloudflare overlay refuses to start without it. |
| `EVERTOLD_DEV_BIND` | optional | `127.0.0.1` | Compose-only. Host address the dev override publishes port 8081 on; `0.0.0.0` opts in to LAN/phone testing. Unused by the app and by production. |
| `EVERTOLD_IMAGE` | optional | blank (`evertold-app`, built here) | Compose-only. A published app image to run instead of building, e.g. `ghcr.io/thegenecode/evertold:<version>`; pin a version, not `latest`, and keep the checkout on the matching `v<version>` tag. A digest pin (`…:<version>@sha256:…`) also works. `scripts/nas-update.sh` refuses to run while it is set. |
| `EVERTOLD_INGRESS` | optional | `cloudflare` | Read by `scripts/prod-compose-args.sh`, not by compose or the app. Picks the production ingress overlay `docker-compose.<value>.yml`: `cloudflare` \| `tailscale` \| `proxy`. An unknown value stops every prod recipe and the updater with an error. |
| `EVERTOLD_PROXY_PORT` | optional | `8081` | Compose-only, `EVERTOLD_INGRESS=proxy`. Port the app is published on at `127.0.0.1` (never another address) for your reverse proxy to forward to. |
| `LITESTREAM_REPLICA_PATH` | required (prod) | — | Host path of a folder on a **different physical disk** from `./data`, where Litestream continuously replicates (example `/mnt/backup/evertold`; create it first). |
| `RESTIC_REPOSITORY` | required (prod) | — | restic repository URL for the daily off-site snapshot, e.g. `rest:http://evertold:CHANGE-ME@backup-host.lan:8000/evertold/` (user/password from the backup machine's `.htpasswd`; letters and numbers only, as `@ # / ?` break the URL). See `docs/ops/BACKUPS.md` § 3 for the one-time off-site setup and the Backblaze B2 swap. |
| `RESTIC_REPOSITORY_LABEL` | optional | `desktop` | Free-text label shown on the Steward's backup screen. |
| `B2_ACCOUNT_ID` | Route B only | blank | Backblaze B2 key ID, passed to the `backup` container when `RESTIC_REPOSITORY` is a `b2:` repository. |
| `B2_ACCOUNT_KEY` | Route B only | blank | Backblaze B2 application key, paired with `B2_ACCOUNT_ID`. Can delete snapshots but not read them. |
| `RESTIC_PASSWORD_FILE` | required (prod) | — | Host path to a file containing only the restic repository password — a file, not an env var, so it never appears in `docker inspect`. **Not recoverable if lost**; back it up off the server. |
| `TAILSCALE_AUTHKEY` | first run (tailscale) | — | Tailscale auth key for the first login of the `tailscale` container; the login is then kept in `./tailscale-state` and the key may expire or be removed. `scripts/prod-compose-args.sh` refuses a first run without it. |
| `TAILSCALE_HOSTNAME` | optional | `evertold` | Tailnet machine name; the public address becomes `https://<name>.<tailnet>.ts.net`. Set `EVERTOLD_PUBLIC_BASE_URL` to match. |
| `UPTIME_PING_URL` | optional | blank | Ping URL from an external uptime monitor (a free healthchecks.io check with a 5-minute period works). Blank turns the uptime signal off. |

## Deploy scripts (your own computer)

Optional push-to-NAS helper scripts (Windows/PowerShell; `docs/ops/UPDATE.md`) — not needed to run Evertold. Read by the scripts that update a NAS over ssh (`scripts/nas-deploy.ps1`), never by the app.

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `EVERTOLD_NAS_HOST` | required (deploy scripts) | none | LAN address or hostname of your server, for example `nas.local`. |
| `EVERTOLD_NAS_USER` | required (deploy scripts) | none | Account to ssh in as, for example `your-nas-user`. It needs the sudoers rule in `docs/ops/UPDATE.md`. |
| `EVERTOLD_NAS_PORT` | optional | `22` | ssh port. |
| `EVERTOLD_NAS_KEY` | optional | `~/.ssh/nas_ed25519` | Path to the private key. The public half goes in the server's `authorized_keys`. |
| `EVERTOLD_NAS_REPO` | optional | `/volume1/docker/evertold/repo` | Where the deploy clone lives on the server (Synology layout shown; any absolute path works). |
| `EVERTOLD_NAS_DOCKER` | optional | `/usr/local/bin/docker` | Absolute path to the docker binary on the server. A non-login ssh shell has no `/usr/local/bin` on its PATH. |
| `EVERTOLD_NAS_SUDO` | optional | `1` | Set `0` only where the ssh account can reach the docker socket directly. |
| `EVERTOLD_NAS_BRANCH` | optional | `main` | Branch the server's clone has checked out. `just nas-deploy` warns when your local `HEAD` differs from it; the server deploys its own checkout regardless. |
| `EVERTOLD_NAS_HEALTH_ATTEMPTS` | optional | `24` | How many times a restore waits for `/api/health` after restarting the app. |
| `EVERTOLD_NAS_HEALTH_DELAY` | optional | `5` | Seconds between those attempts (24 × 5 is two minutes). |

## Development only

Never set these on an instance a family uses.

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `EVERTOLD_DEV_SEED` | optional | `0` | Dev only. Creates a Steward (doubling as their own Journaler) with a device session, a journal, and a starter set of life facts (self, hometown, spouse, two siblings — mirrors `shared/template-cases.json`'s "full" case) at boot, so the API and personalization/fan-out prompts are usable before claim/invite links or a fact-entry screen exist. **Never enable in production** — it mints a live Steward credential. Boot is refused when it is on together with `EVERTOLD_COOKIE_SECURE=1` (as are `EVERTOLD_DEV_MAILBOX_API` and `EVERTOLD_DEV_SEED_API`), so it only runs on plain-http local setups. This is a single-person boot-time fixture for exercising the API; `just demo` (see the [Demo environment](DEVELOPMENT.md#demo-environment) section of the development guide) is the multi-person environment for hands-on testing. |
| `EVERTOLD_DEV_SESSION_TOKEN` | with `EVERTOLD_DEV_SEED=1` | *(unset)* | Cookie value for the seeded dev session. Read only when `EVERTOLD_DEV_SEED=1`, and then required: boot is refused if it is blank or the old public default `dev-steward-token`. Pick any private value (`openssl rand -hex 16`); the curl examples in [API.md](API.md) read it from your shell as `$EVERTOLD_DEV_SESSION_TOKEN`. Changing it between boots seeds an *additional* Steward, journal, and fact set (idempotency is keyed on the token hash) — delete the dev database if you want a clean slate. |
| `EVERTOLD_DEV_MAILBOX` | optional | `0` | Dev only. Write each outgoing message to `data/dev-mail/*.json` instead of contacting a relay. |
| `EVERTOLD_DEV_MAILBOX_API` | optional | `0` | Dev only. Mounts `GET /api/dev/mailbox` so the e2e suite can read that directory, and gates `POST /api/dev/run-jobs` which runs one digest sweep + one email-worker tick synchronously for deterministic delivery testing. **Never enable in production** — the mailbox route serves every emailed link in plaintext. |
| `EVERTOLD_DEV_SEED_API` | optional | `0` | Development only. Mounts `POST /api/dev/bulk-entries` so end-to-end tests can create a large journal quickly. It has no sign-in check. Boot is refused when it is on together with `EVERTOLD_COOKIE_SECURE=1`. |
