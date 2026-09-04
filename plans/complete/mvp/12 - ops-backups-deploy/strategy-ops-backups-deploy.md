# Strategy: Ops, backups & NAS deployment (MVP phase 12)

## Overview

Evertold currently ships a single-service `docker-compose.yml` with a commented-out
`cloudflared` stub, no backups, no security headers, no middleware of any kind, and an
entrypoint that runs `alembic upgrade head` with nothing standing between a bad migration
and the family's memories. This strategy closes all of that: a tunnel-only production
compose profile, layered backups (Litestream continuous replication inside the house +
nightly encrypted restic snapshots off the NAS), a restore drill that is *run for real*, a
security pass, and a migration gate that refuses to proceed when the pre-migration backup
fails.

The acceptance bar is **"grandma's memories survive a dead NAS"** — so no phase is done
until an artifact exists that a *different machine* can restore from. Phase 7 proves it.

It is phased because the work spans four layers (compose/ops shell, backend middleware, a
new `evertold.ops` package, and a SvelteKit admin screen) and roughly 1800 new production
lines. Each phase is sized to complete in a single `/implement-plan` session, so a
token/time-limit kill loses at most one phase. This mirrors the seven-phase shape of
`plans/complete/11 - email-notifications/`.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| In-house continuous replica | **Litestream** file replica to a second NAS volume (`/backup/litestream`) | Continuous WAL shipping means the worst case is seconds of loss, not a day. A file replica needs no credentials and no network. Swapping to S3/B2 later is a `replica:` block edit, nothing else. |
| Off-site snapshots | **restic → `rest-server` on the Windows desktop PC** (`rest:http://<desktop>:8000/evertold`) | User decision. Zero recurring cost, no vendor account, encrypted at rest by restic. `RESTIC_REPOSITORY` is a single env var, so the documented **Backblaze B2 swap is a one-line change** if the residual risk below ever bites. |
| Residual risk (accepted, documented) | Desktop PC is in the same building as the NAS | A house fire or theft takes both copies. Mitigations shipped: (a) loud staleness warning in Steward admin when the desktop has been asleep, (b) `docs/ops/BACKUPS.md` documents both the B2 swap and a quarterly cold-copy-to-external-drive step as the third leg. |
| Ingress | **Tunnel-only.** No published port in production | User decision. `Secure` cookies then always hold — there is no plain-http path an elder can land on and silently fail to stay signed in. `docs/ops/DEPLOY.md` records the tradeoff: a home-internet outage means nobody reads the journal, even on the same wifi. |
| Compose file layout | `docker-compose.yml` (base, **no published ports**) + `docker-compose.override.yml` (dev, auto-merged, publishes 8081) + `docker-compose.prod.yml` (explicit `-f`) | Compose merges `ports` **additively** — a published port cannot be removed by an override. So the port must live in the dev file, not the base. This is the canonical Docker pattern and keeps zero duplication of the `app` service. |
| Backup status transport | **JSON status files on the data volume**, not a DB table | The backup sidecar must never open the SQLite file the app owns (Litestream is the only process allowed near it). No migration, and the status survives independently of the database it describes — which is exactly the failure mode it exists to report. |
| CSP split | SvelteKit `kit.csp` (`mode: 'hash'`) owns `script-src`/`style-src` in a `<meta>` tag; the **backend header omits `default-src`/`script-src` entirely** and carries only `frame-ancestors`, `object-src`, `base-uri`, `form-action` + HSTS | Two CSP policies are enforced as an *intersection*. A backend `default-src 'self'` would block SvelteKit's inline bootstrap script no matter what hashes the meta policy allows. `frame-ancestors` and HSTS are ignored in `<meta>`, so they must be headers. Getting this split wrong bricks the SPA. |
| Client IP behind the tunnel | `CF-Connecting-IP`, gated on `EVERTOLD_TRUSTED_PROXY=1` | Today `client_bucket()` reads `request.client.host`, which behind `cloudflared` is the **sidecar's container IP for every visitor** — so all of the internet shares one rate-limit bucket. This is a live latent bug the tunnel would introduce, not a nice-to-have. |
| Migration gate | `sqlite3.Connection.backup()` (online backup API) + `PRAGMA integrity_check` + `PRAGMA foreign_key_check` on the *copy* | `cp` of a WAL-mode database is not a valid backup. The online backup API is WAL-safe and is stdlib. Verifying the copy — not the original — is what makes the gate meaningful. |
| Uptime signal | healthchecks.io-class **dead-man's switch**, pinged from the backup sidecar's crontab after a successful `/api/health` poll | Only an *external* observer can notice the NAS is unreachable. A cron that pings on success and goes silent on failure covers "the app is broken" and "the whole NAS is off" with one mechanism. |
| Rate-limiter | Extend the existing in-process `evertold.auth.ratelimit` | One container, one family — a Redis-shaped abstraction still buys nothing (per that module's own docstring). Sync/search get *per-session* buckets rather than per-IP so one household NAT does not throttle itself. |

## Architecture Overview

```
evertold/
├── docker-compose.yml              # base: app only, NO published ports        [P1]
├── docker-compose.override.yml     # dev: publishes 8081 (auto-merged)         [P1]
├── docker-compose.prod.yml         # cloudflared + litestream + backup, limits [P1,P4]
├── ops/
│   ├── litestream.yml                                                          [P4]
│   ├── Dockerfile.backup           # alpine + restic + sqlite + curl + crond   [P4]
│   └── backup/
│       ├── crontab                                                             [P4,P7]
│       ├── restic-backup.sh        # nightly snapshot + forget/prune + status  [P4]
│       ├── litestream-status.sh    # poll `litestream snapshots` -> status     [P4]
│       └── uptime-ping.sh          # health poll -> dead-man's-switch ping     [P7]
├── scripts/
│   ├── entrypoint.sh               # now calls evertold.ops.migrate            [P6]
│   ├── nas-update.sh               # explicit -f flags                         [P1]
│   ├── compose-smoke.sh            # + claim-link flow                         [P7]
│   └── restore-drill.sh            # THE headline deliverable                  [P7]
├── docs/ops/
│   ├── DEPLOY.md                   # DNS -> tunnel -> hostname, for future-you [P1]
│   ├── VPS-MIGRATION.md                                                        [P1]
│   ├── SECURITY.md                 # what is enforced and where                [P3]
│   ├── BACKUPS.md                  # layers, retention, cost, B2 swap          [P4]
│   ├── UPDATE.md                   # one page, boring                          [P6]
│   └── RESTORE-DRILL.md            # how to run it, quarterly cadence          [P7]
├── backend/src/evertold/
│   ├── middleware/
│   │   ├── __init__.py                                                         [P2]
│   │   ├── security_headers.py                                                 [P2]
│   │   └── body_limit.py                                                       [P2]
│   ├── logging_config.py           # redaction filter + rotating file handler   [P3]
│   ├── auth/ratelimit.py           # + client_ip(), session_bucket()            [P2,P3]
│   ├── ops/
│   │   ├── __init__.py                                                         [P5]
│   │   ├── backup_status.py        # read status JSON, compute staleness       [P5]
│   │   ├── prebackup.py            # online backup + integrity gates           [P6]
│   │   ├── migrate.py              # gated migration entry point               [P6]
│   │   └── manifest.py             # row counts + entry digests + spot checks  [P7]
│   └── api/admin.py                # + GET /api/admin/backups/status           [P5]
└── frontend/src/
    ├── vite.config.ts              # + kit.csp hash mode                       [P2]
    ├── lib/api/adminBackups.ts                                                 [P5]
    ├── lib/admin/backupHealth.ts   # pure presentation, mirrors emailHealth.ts [P5]
    └── routes/admin/backups/+page.svelte                                       [P5]
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/search/maintenance.py` | `check_integrity` (uses FTS5 `rank=1` — **do not reimplement**, `rank=0` silently passes on real drift) and `rebuild_index`. The drill shells out to `python -m evertold.search.maintenance` and reads its exit code. |
| `backend/src/evertold/auth/ratelimit.py` | `RateLimiter`, `RateLimit`, `client_bucket` — extend, don't replace. |
| `backend/src/evertold/migrations.py` | `alembic_config()`, `upgrade_to_head()` — the gated migrate CLI wraps this. |
| `backend/src/evertold/api/admin.py` `email_status()` (L349) + `EmailStatusOut` | The exact shape the backup-status endpoint copies: Steward-only router (auth declared on the router, not per-route), flat Pydantic status model. |
| `frontend/src/lib/admin/emailHealth.ts` | The pure-presentation split (`now` injectable, functions choose copy but never author it) that `backupHealth.ts` mirrors. |
| `frontend/src/routes/admin/email/+page.svelte` + `+layout.svelte` nav | Page and nav-entry pattern for `/admin/backups`. |
| `backend/src/evertold/instance.py` | Write-to-temp-then-`replace()` atomic file pattern, for the manifest writer. |
| `backend/tests/conftest.py` | `run_migrations()`, `db_session`, the autouse rate-limiter reset, and the `EVERTOLD_DATA_DIR` + `get_settings.cache_clear()` dance every ops test needs. |
| `backend/src/evertold/db.py` `_set_sqlite_pragmas` | The WAL/busy_timeout/foreign_keys contract a restored database must still satisfy. |
| `scripts/compose-smoke.sh` | The wait-for-health loop the restore drill reuses verbatim. |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `ops-backups-deploy-phase-01.md` | Production compose & tunnel | Tunnel-only prod profile with resource limits + log rotation; deploy and VPS-migration runbooks | — |
| 2 | `ops-backups-deploy-phase-02.md` | Edge trust & security headers | Real client IP behind cloudflared, CSP/HSTS/frame-ancestors, request size caps | Phase 1 |
| 3 | `ops-backups-deploy-phase-03.md` | Rate limits, log hygiene & audit | Sync/search limits, token redaction + log rotation, `just audit` in `check` | Phase 2 |
| 4 | `ops-backups-deploy-phase-04.md` | Backup engines | Litestream sidecar + restic backup sidecar writing machine-readable status JSON | Phase 1 |
| 5 | `ops-backups-deploy-phase-05.md` | Backup status API & admin screen | `/api/admin/backups/status` + `/admin/backups` with loud staleness warning | Phase 4 |
| 6 | `ops-backups-deploy-phase-06.md` | Migration safety gate | Pre-migration online backup + integrity gates that refuse to migrate; update runbook | Phase 1 |
| 7 | `ops-backups-deploy-phase-07.md` | Restore drill, uptime ping & the real run | `scripts/restore-drill.sh` green on a real run; dead-man's-switch ping; extended smoke | Phases 4, 5, 6 |

Each phase is sized to finish in one `/implement-plan` session (≤8 steps, ≤400 new
production lines).

**Phases 4 and 6 are independent of 2–3** — if a session budget is tight, 1 → 4 → 5 → 6 → 7
delivers the backup story end to end and the security pass can follow.

## Deferred / Out of Scope for v1

- **Multi-instance orchestration / autoscaling.** One family, one container. Explicitly rejected.
- **Cloudflare Access on family-facing paths.** Double login breaks elder UX
  (`docs/ARCHITECTURE.md` §Deployment, `docs/UX-PRINCIPLES.md` §15). Access on `/admin` only
  is noted as a future option in `docs/ops/DEPLOY.md` but not implemented — the Steward's
  password already gates it.
- **Backblaze B2 as the shipped off-site target.** Documented as a one-env-var swap in
  `docs/ops/BACKUPS.md` with costs, not wired up.
- **Automated quarterly drill scheduling.** The drill is deliberately a human-run script with
  a calendar reminder — an automated drill nobody reads is worse than a manual one somebody
  does. Cadence documented in `docs/ops/RESTORE-DRILL.md`.
- **Media/blob backups.** v1 is typed text only; `data/` is snapshotted whole, so media is
  covered the day it lands, with no plan change.
- **Litestream point-in-time restore UI.** CLI only.

## End-to-End Verification

After all seven phases:

```bash
# 1. Backend + frontend green
just check                       # lint-api, test-api, lint-web, test-web, test-e2e, audit

# 2. Production stack comes up tunnel-only and is reachable at the real hostname
just prod-up
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps   # 4 services healthy
curl -fsS https://<your-hostname>/api/health | grep '"journal_mode":"wal"'

# 3. Every security header is present on the real origin
curl -sSI https://<your-hostname>/ | grep -Ei 'strict-transport|content-security|x-content-type|referrer'
# and the SPA still boots (no CSP violations in the browser console)

# 4. Both backup layers are fresh
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backup \
    cat /data/backup-status/litestream.json /data/backup-status/restic.json
# and the Steward screen agrees:
open https://<your-hostname>/admin/backups        # both targets green, no staleness banner

# 5. THE ACCEPTANCE BAR — restore onto a machine that is not the NAS
bash scripts/restore-drill.sh --from restic       # must print "DRILL PASS"
bash scripts/restore-drill.sh --from litestream   # must print "DRILL PASS"

# 6. The migration gate really refuses
docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm \
    -e EVERTOLD_PRE_MIGRATION_DIR=/nonexistent app \
    uv run --no-sync python -m evertold.ops.migrate   # must exit non-zero, must NOT migrate

# 7. Uptime signal is live
docker compose -f docker-compose.yml -f docker-compose.prod.yml stop app
# healthchecks.io must page the Steward within its grace window; then:
docker compose -f docker-compose.yml -f docker-compose.prod.yml start app
```

Record the phase-7 drill output in `docs/ops/RESTORE-DRILL.md` under "Drill log" — the
first real green run is the phase-12 acceptance artifact.
