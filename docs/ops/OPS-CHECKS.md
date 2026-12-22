# Checking changes to the deploy and backup files

**Who this is for:** contributors, and anyone changing `docker-compose*.yml`, `Dockerfile`, `ops/` or `scripts/`.

**You need:** a dev checkout with Docker; some checks need the production stack on a real server.

**Time:** 5 minutes for the smoke test; longer for the full set.

Running Evertold for a family never needs this page; [DEPLOY.md](DEPLOY.md) and [UPDATE.md](UPDATE.md) do.

## Quick local run of the container

For quick local testing (dev-shaped, publishes port `8081`, no tunnel):

```sh
cp .env.example .env      # then edit if the defaults don't suit
docker compose up -d --build
curl http://localhost:8081/api/health
```

`bash scripts/compose-smoke.sh` (or `just smoke`) does that end to end — build, start, poll
until healthy, assert `"journal_mode":"wal"`, tear down — and is the acceptance check for a
deploy.

## Before a change to the production compose file

- `just compose-check` validates both compose profiles (`docker compose config -q`). It proves
  the files are well-formed, not that a host will accept them.
- `just prod-profile-check` creates (never starts) the production containers on this host with
  stub images, then tears them down. A container setting this kernel does not support fails
  there instead of half-way through a real deploy.
- `just check-ops` runs `compose-check`, `prod-profile-check`, the compose smoke test, the
  quickstart smoke test and a full restic restore drill. Only a create on the real host proves
  that host accepts the container settings, so run it on the server too, not just a dev box.

## Backup engines

These run on the Docker host (your server), not in pytest — pytest
covers *parsing* the status files (`backend/tests/test_backup_status.py`), and the true
end-to-end proof is [the restore drill](RESTORE-DRILL.md). Run through this checklist after
standing the stack up or after any change to `ops/`:

- [ ] `just compose-check` — prod invocation exits 0; every service (`app`,
      your route's way in, `litestream`, `backup`) resolves.
- [ ] `just compose-check` with `RESTIC_REPOSITORY` unset in `.env` — fails with
      `set RESTIC_REPOSITORY in .env`, not a crash-looping container.
- [ ] `docker compose $(bash scripts/prod-compose-args.sh) build backup` — image
      builds; `docker run --rm <img> restic version` prints a version.
- [ ] Litestream config accepted: run the pinned image against `ops/litestream.yml` with a
      `-exec true` (or that version's dry-run equivalent) and confirm there's no schema
      error and the startup log has no `unrecognized or duplicate key` WARN — this is the
      "silently replicates nothing" guard.
- [ ] `restic-backup.sh` writes status on success — run it in the container against a
      throwaway local repo (`RESTIC_REPOSITORY=/tmp/repo`) with seeded `/data`; exits 0,
      `data/backup-status/restic.json` exists, parses as JSON, `ok` is `true`,
      `snapshot_id` is non-null.
- [ ] `restic-backup.sh` writes status on failure — same, but with `RESTIC_REPOSITORY`
      pointed at an unreachable host; exits non-zero, status file is still written with
      `ok: false` and a non-null `error`. The failure path must never leave a stale green
      file behind.
- [ ] `restic-backup.sh` produces valid JSON even from a quote-bearing error message —
      force an error containing `"`; `jq . data/backup-status/restic.json` still succeeds.
- [ ] `litestream-status.sh` reports a stopped replica correctly — point it at a replica
      directory whose newest file is 3 hours old and an `evertold.db-wal` 1 hour old; `ok` is
      `false`, `finished_at` is the **old** replica mtime, not the current time.
- [ ] `litestream-status.sh` stays green on an idle database — replica 3 hours old, db and WAL
      4 hours old; `ok` is `true`, `finished_at` ≈ now.
- [ ] `litestream-status.sh` with no replica directory at all — empty mount; `ok` is
      `false`, `finished_at` is `null`, and the script still exits 0 (it's reporting a
      problem, not itself failing).
- [ ] `GET /api/admin/attachments/integrity` reports `missing_count: 0` after standing the
      stack up.

## Restore drill

These can't run in pytest (they need Docker and real containers) and aren't the quarterly
drill itself — run them after any change to `scripts/restore-drill.sh`, the compose files, or
`ops/`, on a Docker host.

Fix the restore path, never the assertion. The only legitimate manifest change is excluding a
table by name, with a comment saying why.

- [ ] **Drill isolation guard** — point `DRILL_DIR` at the repo's own `./data` and run the
      script. It refuses, exits non-zero, and `./data` is untouched.
- [ ] **Drill requires an explicit source** — run `scripts/restore-drill.sh` with no `--from`.
      Usage error, exit non-zero.
- [ ] **Green restic drill** — `just drill restic`. `DRILL PASS`; every check row PASS.
- [ ] **Green litestream drill** — `just drill litestream`. `DRILL PASS`.
- [ ] **Drill detects a bad restore** — run with `--keep`, corrupt the restored file (e.g.
      truncate `evertold.db` in the scratch data dir) between the restore and verify steps,
      then re-run just the verify commands by hand against that scratch dir. `DRILL FAIL`,
      naming the failing check — this is what proves the drill can actually fail, not just
      always print PASS. Evidence: the drill's ability to fail was proven by corrupting a
      restored database by hand: `PRAGMA integrity_check` reported `database disk image is
      malformed`.
- [ ] **Extended smoke** — `just smoke`. `SMOKE OK`, including the claim round-trip and the
      single-use-rejection (re-claim returns 400).
- [ ] **Uptime ping when healthy** — with a `UPTIME_PING_URL` pointed at something you can
      observe (e.g. a `webhook.site` URL, or a local `nc -l`), run
      `docker compose $(bash scripts/prod-compose-args.sh) exec backup /opt/backup/uptime-ping.sh`.
      The monitor records a ping.
- [ ] **Uptime ping when the app is down** — stop `app`
      (`docker compose $(bash scripts/prod-compose-args.sh) stop app`), run the
      same script. No success ping; if the monitor supports `/fail` it records a failure ping
      instead, and either way the real monitor pages after its grace period elapses.
