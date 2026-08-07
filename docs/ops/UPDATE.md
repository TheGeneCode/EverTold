# Updating the NAS deployment

One page. Numbered. Boring on purpose — an update is not the moment for cleverness.

1. **Before you start** — open `/admin/backups` and confirm both targets are green. If the
   off-site target is stale, fix that first; an update is the worst time to be relying on a
   backup you have not got.
2. **Pull** — `cd /volume1/docker/evertold/repo && git pull --ff-only`.
3. **Update** — `just prod-rebuild` (or let `scripts/nas-update.sh` do it on its schedule).
   Note that migrations run automatically inside the container and are gated. Periodically
   (not every update — it's slow and destructive to its own scratch data, never to `./data`)
   run `just check-ops` on the Docker host: it validates both compose profiles, runs the
   compose smoke test, and runs a full restic restore drill, so drift in `ops/` gets caught
   before it matters.
4. **Watch it come up** — `just prod-logs`. Expect `Pre-migration backup written to …`, then
   `Migration complete`, then uvicorn's startup line.
5. **Verify health** — `curl -fsS https://<hostname>/api/health` shows `"journal_mode":"wal"`
   and a `schema_revision` matching `cd backend && uv run alembic heads`.
6. **Verify the app** — sign in as Steward, open one journal, open one entry, run one search.
   Sixty seconds, and it catches what a health check cannot.
7. **If the container will not start** — the troubleshooting table:

   | Symptom | Exit code in the log | What it means | What to do |
   |---|---|---|---|
   | `REFUSING TO MIGRATE: no verified pre-migration backup` | 2 | Disk full, or `data/pre-migration` is not writable | Free space or fix permissions, then restart. **Do not** bypass the gate. |
   | `REFUSING TO MIGRATE: the live database is damaged` | 3 | `integrity_check`/`foreign_key_check` failed on the live file | Stop. Restore per `docs/ops/RESTORE-DRILL.md`. A copy is preserved in `data/pre-migration/`. |
   | Alembic error after the backup line | 1 | The migration itself failed | The pre-migration copy is intact; restore it over `data/evertold.db` with the app stopped, then report the migration bug. |

8. **Rolling back** — `git checkout <previous-tag> && just prod-rebuild`, and if the schema
   moved, stop the app and copy the matching file out of `data/pre-migration/` back to
   `data/evertold.db` (with its `-wal`/`-shm` siblings removed). Downgrade migrations are not
   exercised in production — the pre-migration backup file is the supported rollback path, not
   `alembic downgrade`.
9. **Bumping the pinned images** — `cloudflared` and `litestream` are pinned in
   `docker-compose.prod.yml` on purpose. Bump one at a time, and re-run
   `scripts/restore-drill.sh` after a litestream bump specifically, since its on-disk format
   is what the drill depends on.
