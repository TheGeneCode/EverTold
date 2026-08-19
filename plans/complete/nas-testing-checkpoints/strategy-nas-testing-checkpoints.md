# Strategy: NAS Testing Loop & State Checkpoints

## Overview

Two related capabilities, both aimed at the same goal: making the NAS a place where alpha/beta
testing actually happens instead of a place code is deployed to once and feared. The first
half hardens and automates the deploy loop — a NAS-side updater that cannot strand itself on a
stale image, a scheduled run, and a push-button deploy plus `.env` sync from the Windows dev
box. The second half adds **checkpoints**: named, verified SQLite snapshots of a whole
instance's state, saved and restored by CLI, so a family/people/audience/facts world built
*through the app* can be frozen, tested against, wiped, reverted, and overwritten as testing
moves forward.

Phase 12 (`plans/complete/12 - ops-backups-deploy/`) already shipped the production compose
profile, `scripts/nas-update.sh`, backups, and `docs/ops/{DEPLOY,UPDATE,BACKUPS,RESTORE-DRILL}.md`.
This strategy does **not** rebuild any of that — it fixes the one real defect in the updater,
schedules it, and adds the dev-box-side and checkpoint-side tooling that phase 12 left out.

Each phase is sized to complete in a single `/implement-plan` session, so a token or time
limit kills at most one phase; `/implement-plan` resumes from its checkpoint file on re-run.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Checkpoint format | Verified `sqlite3.Connection.backup()` copy of `data/evertold.db` | Captures **everything** — device sessions, claim/invite token hashes, cadence state, `entry_fts` — so after a revert every persona device is still signed in. An export archive would drop all of that and force a re-claim on each test device after every restore. `ops/prebackup.py` already implements the verified-copy pattern (WAL-safe `.backup()`, integrity-check the *copy*, keep a failed copy as evidence). |
| Checkpoint identity | A directory `<data_dir>/checkpoints/<name>/` holding `db.sqlite` + `meta.json` | A directory, not a bare file, so metadata (schema revision, counts, note, sha256) travels with the snapshot and a future phase can add sidecar files without a format break. Living **under `data_dir`** means it is `backend/data/checkpoints` locally and `/data/checkpoints` in the container — which is `./data/checkpoints` on the NAS host, reachable by scp without entering the container, and already covered by `.gitignore`'s `data/`. |
| Restore safety | Two independent layers: an opt-in `data/.testing-instance` marker, **and** an always-taken `_pre-restore` auto-checkpoint | "Memories are sacred" (CLAUDE.md) outranks convenience. A restore aimed at a real family database fails loudly on the missing marker; even a `--force`d restore is reversible, because the thing it overwrote was snapshotted first. Mirrors `demo_seed/reset.py`'s `.demo-seed` marker guard, which renames rather than deletes. |
| Schema drift | Restore runs `upgrade_to_head()` after the swap; **refuses** when the checkpoint's revision is unknown to the current code | Forward migration is exercised in CI and in `ops/migrate.py`. Downgrade migrations are explicitly not supported in production (`docs/ops/UPDATE.md` §8), so a newer-than-code checkpoint must be a hard error, not a silent `alembic downgrade`. |
| Deploy trigger | Both: hardened `scripts/nas-update.sh` on a NAS schedule **and** `just nas-deploy` from Windows | The schedule keeps the NAS current unattended; the push-button gives a deterministic "deploy exactly this commit now, and show me it came up" for an active testing session. |
| Deploy correctness | A `.deployed_commit` stamp file written only after a fully successful build | The current `nas-update.sh` keys its rebuild off `git pull` printing "Already up to date". Once a build fails, the pull has already moved HEAD, every later run sees "Already up to date", skips `--build`, and the stack serves the stale image forever. `personal-agents/scripts/nas-update.sh` hit exactly this (six nights stranded) and fixed it with a stamp file; the same fix ports directly. |
| NAS-side scripting language | POSIX `sh`/`bash` only, no `just`, no `uv` | Synology DSM has neither. `docker-compose.prod.yml` and `nas-update.sh` already assume raw `docker compose`; anything new that runs on the NAS must too. Checkpoint operations on the NAS run *inside* the app container (`docker compose exec`), which does have Python and the package installed. |
| Windows-side scripting language | PowerShell, mirroring `scripts/demo.ps1` | Already the repo's convention for dev-box orchestration (`just demo` shells out to `scripts/demo.ps1`), and `personal-agents/scripts/sync-env-to-nas.ps1` is a working, hard-won template for scp-to-Synology (`-O` legacy protocol, `-P` vs `-p`, `IdentitiesOnly`). |
| Checkpoint transport | `scp` over the same ed25519 key, both directions | Checkpoints are a few hundred KB to a few MB. No new service, no new port, no new secret. |

## Architecture Overview

```
scripts/
  nas-update.sh              MODIFIED  stamp-file deploy, fetch/reset, ERR trap, status file
  nas-install-schedule.sh    NEW       install the updater on a NAS schedule (root crontab)
  nas-deploy.ps1             NEW       push-button: sync env, ssh, pull, rebuild, health-check
  sync-env-to-nas.ps1        NEW       copy .env (and cloudflared token) to the NAS checkout
  nas-checkpoint.ps1         NEW       push/pull/save/restore a checkpoint on the NAS over ssh
  demo.ps1                             unchanged
backend/src/evertold/
  checkpoint/                NEW
    __init__.py                        public surface: CheckpointError, save, restore, list_, delete
    meta.py                  NEW       CheckpointMeta frozen dataclass + read/write/verify
    store.py                 NEW       name validation, paths, save/restore/list/delete
    __main__.py              NEW       `python -m evertold.checkpoint save|restore|list|delete|enable`
  ops/prebackup.py           MODIFIED  `current_revision()` promoted here from ops/migrate.py
  ops/migrate.py             MODIFIED  imports `current_revision` instead of defining `_current_revision`
  config.py                  MODIFIED  `checkpoint_dir: Path | None` setting
backend/tests/
  test_checkpoint_meta.py    NEW
  test_checkpoint_store.py   NEW
  test_checkpoint_cli.py     NEW
ops/backup/restic-backup.sh  MODIFIED  --exclude /data/checkpoints
<data_dir>/checkpoints/      NEW (already gitignored via data/)  <name>/db.sqlite + <name>/meta.json
docs/ops/
  UPDATE.md                  MODIFIED  the scheduled/push-button update loop
  DEPLOY.md                  MODIFIED  §11 scheduling the updater
  CHECKPOINTS.md             NEW       the whole checkpoint workflow, dev box and NAS
justfile                     MODIFIED  nas-deploy, nas-env, ckpt-* recipes
.env.example                 MODIFIED  EVERTOLD_CHECKPOINT_DIR, NAS_* deploy vars
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/ops/prebackup.py` | `integrity_check()`, and the whole rationale for `.backup()`-not-`shutil.copy` / check-the-copy / keep-a-failed-copy. `make_backup()`'s body is the template for the checkpoint snapshot. |
| `backend/src/evertold/ops/migrate.py:30` | `_current_revision()` — promote to `prebackup.current_revision()` rather than writing a second one. |
| `backend/src/evertold/demo_seed/reset.py` | The marker-guard shape (`RefusedToResetError`, refuse-unless-`--force`), `db.reset_engine()` before touching the file, and deleting `-wal`/`-shm` siblings after a swap. |
| `backend/src/evertold/demo_seed/__main__.py` | argparse CLI shape, `logging.basicConfig(level=INFO, format="%(message)s")`, `sys.exit(1)` on a refused destructive op, `--force`. |
| `backend/src/evertold/migrations.py` | `upgrade_to_head()`. |
| `backend/src/evertold/db.py` | `reset_engine()`, `session_scope()`. |
| `backend/src/evertold/config.py` | `Settings` (`env_prefix="EVERTOLD_"`), `get_settings()` + `get_settings.cache_clear()`. |
| `personal-agents/scripts/nas-update.sh` | Stamp-file deploy, `git fetch` + ff-or-hard-reset, `trap 'on_error $LINENO' ERR`. |
| `personal-agents/scripts/sync-env-to-nas.ps1` | scp-to-Synology mechanics: `-O` (SFTP subsystem is disabled on DSM sshd), `-P` for scp vs `-p` for ssh, `-o IdentitiesOnly=yes`, batched `chmod 600` in one ssh call. |
| `scripts/demo.ps1` | `Wait-ForUrl`, `$ErrorActionPreference = "Stop"`, `$RepoRoot = Split-Path -Parent $PSScriptRoot`, `$LASTEXITCODE` checks. |
| `backend/tests/conftest.py` | `tmp_path` + `monkeypatch` fixtures, `run_migrations()`, `db_session`. |
| `justfile` | Recipe style; `set windows-shell := ["sh", "-c"]` means every recipe body is `sh`, so PowerShell scripts are invoked as `powershell -NoProfile -ExecutionPolicy Bypass -File ...` (see the `demo` recipe). |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `nas-testing-checkpoints-phase-01.md` | NAS updater hardening + schedule | `scripts/nas-update.sh` cannot strand itself; a status file records every run; `scripts/nas-install-schedule.sh` puts it on a NAS schedule; docs say how | — |
| 2 | `nas-testing-checkpoints-phase-02.md` | Dev-box deploy toolkit | `scripts/sync-env-to-nas.ps1` + `scripts/nas-deploy.ps1` + `just nas-env` / `just nas-deploy` / `just nas-logs`: one command from Windows to deployed-and-health-checked | 1 |
| 3 | `nas-testing-checkpoints-phase-03.md` | Checkpoint core | `evertold.checkpoint` — verified snapshot save, guarded reversible restore, list, delete; `current_revision` promoted; full unit tests | — |
| 4 | `nas-testing-checkpoints-phase-04.md` | Checkpoint CLI + recipes + docs | `python -m evertold.checkpoint`, `just ckpt-*`, `docs/ops/CHECKPOINTS.md`, `.env.example`, restic exclude | 3 |
| 5 | `nas-testing-checkpoints-phase-05.md` | Checkpoint transport to/from the NAS | `scripts/nas-checkpoint.ps1` + `just ckpt-push` / `ckpt-pull` / `ckpt-nas-save` / `ckpt-nas-restore`: build state on the NAS, pull it home, push a fixture back | 2, 4 |

Phases 1–2 and 3–4 are independent tracks; only phase 5 needs both. If the NAS is the more
urgent need, run 1 → 2 and stop there.

## Deferred / Out of Scope for v1

- **A Steward-facing checkpoint UI.** CLI + `just` only, per the design decision. A flag-gated
  `/admin` panel is a clean follow-up once the CLI's semantics have been used in anger.
- **Export-archive checkpoints.** The snapshot format was chosen precisely because it keeps
  sessions. If a migration-proof, diffable artifact is later wanted, `just export` already
  produces one — a checkpoint can gain an optional sidecar archive without a format break.
- **Checkpoints in git.** `.gitignore` blocks `*.db`/`*.sqlite*` and `data/` deliberately, and a
  snapshot carries session and claim-token hashes. Checkpoints live under `data_dir`, so they are
  already ignored; transport is scp. They are also excluded from restic — off-site backup space is
  for memories, not test fixtures.
- **Automatic checkpointing on a schedule.** That is what backups are for (`docs/ops/BACKUPS.md`);
  checkpoints are deliberate, named, human-triggered.
- **Restoring a checkpoint into a *running* container.** Restore requires the app stopped;
  phase 5's NAS wrapper stops and restarts it around the operation.
- **Cross-instance checkpoint import.** A checkpoint carries `instance.py`'s instance id, so
  restoring one onto a different instance changes that instance's identity. Documented as a
  known property, not solved.

## End-to-End Verification

After all five phases:

1. `cd backend && uv run pytest -x -q -n auto` and `just lint-api` — green, 0 warnings.
2. `just compose-check` — both profiles still parse.
3. **Deploy loop:** commit a trivial change, push, then `just nas-deploy`. Expect the script to
   sync `.env`, ssh in, fetch, rebuild, wait for `/api/health`, and print the deployed commit.
   Re-run it immediately: expect the no-op path (`images already built from <sha>`) and no rebuild.
4. **Deploy resilience:** on the NAS, `echo deadbeef > /volume1/docker/evertold/.deployed_commit`,
   run `scripts/nas-update.sh`, and confirm it rebuilds rather than skipping. Then break the
   build (a syntax error on a branch), run it, and confirm the stamp is *unchanged* and the
   next run retries.
5. **Schedule:** confirm the installed schedule fires — `tail /volume1/docker/evertold/update.log`
   shows a fresh `=== auto-update finished` line after the interval.
6. **Checkpoint round-trip, dev box:** `just demo`, click through the app to add a person, an
   audience and a life fact, then `just ckpt-save alpha-1`. Change more data. `just ckpt-restore alpha-1`.
   Reload the browser without re-claiming — the earlier state is back and the session still works.
7. **Checkpoint overwrite:** `just ckpt-save alpha-1` again without `--overwrite` → refuses;
   with `--overwrite` → succeeds and `meta.json`'s `created_at` moves.
8. **Checkpoint safety:** `rm data/.testing-instance`, then `just ckpt-restore alpha-1` → refuses
   with the marker message and exit 1. Confirm `checkpoints/_pre-restore-*/` exists from step 6
   and restoring *it* returns the pre-restore state.
9. **Transport:** `just ckpt-push alpha-1`, then on the NAS `just ckpt-nas-restore alpha-1`.
   Open the tunnel hostname and confirm the seeded family is there. Build more state through the
   app, `just ckpt-nas-save alpha-2`, `just ckpt-pull alpha-2`, and restore it locally.
10. `just check` — the full pre-commit gate.
