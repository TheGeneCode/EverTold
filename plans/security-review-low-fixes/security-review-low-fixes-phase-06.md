## Phase Context
Phase 6 of 6. Phases 1–5 closed BACKLOG #33–#42 and the automation half of #43; phase 5
digest-pinned every `FROM` in `Dockerfile` (keep those pins intact). This phase closes the
rest of #43: the app container runs uvicorn as root with `./data` mounted read-write. Index:
`plans/security-review-low-fixes/strategy-security-review-low-fixes.md`.
Run after `security-review-low-fixes-phase-05.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes
from its checkpoint.

# Plan: Non-root app container (BACKLOG #43, remainder)

## Context
`Dockerfile` has no `USER`, so `scripts/entrypoint.sh` runs migrations and uvicorn as root,
with the family's database and attachments mounted read-write. Any code-execution bug in
the app is then root inside the container, with write access to every memory. The NAS's
existing `./data` is root-owned. The Litestream sidecar, the backup sidecar, host-side
restores (`scripts/restore-drill.sh`) and every `docker compose exec app ...` in the ops scripts
also write into `/data` as root, so a plain `USER` line would break the first restore after it.
After this phase the app process always runs as uid 10001, and `/data` ownership is
repaired on every start.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Runtime image | `Dockerfile` final stage (line ~36: `FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim@sha256:…`, `WORKDIR /app`, `ENV EVERTOLD_DATA_DIR=/data`, `COPY ... /app`, `CMD ["sh", "/app/entrypoint.sh"]`) |
| Entrypoint | `scripts/entrypoint.sh` (today: `set -e`; `uv run --no-sync python -m evertold.ops.migrate`; `exec uv run --no-sync uvicorn evertold.main:app --host 0.0.0.0 --port 8000`) |
| Exec call sites | `scripts/nas-checkpoint.ps1:125` (`exec -T app uv run --no-sync python -m evertold.checkpoint`), `:168` (probe); `scripts/restore-drill.sh:251,258,263,292,415,421,450`; `docs/ops/CHECKPOINTS.md:71,96`; health probes `scripts/nas-deploy.ps1:278`, `scripts/nas-update.sh:201` (read-only `python -c urllib`) |
| Ops tests that pin script text | `backend/tests/test_ops_deploy_scripts.py`, `test_ops_compose.py`, `test_ops_manifest.py` (grep `uv run --no-sync`) |
| Sidecars sharing `/data` | `docker-compose.prod.yml` `litestream` (root, rw), backup service (`ops/Dockerfile.backup`, mounts `./data`) |
| Smoke | `just smoke` (`scripts/compose-smoke.sh`), `just compose-check`, `just prod-profile-check` |

## Approach
The image gets a system user `evertold` with fixed uid/gid 10001. The entrypoint starts as root
only to repair ownership: `find /data -xdev \( ! -user 10001 -o ! -group 10001 \) -exec chown 10001:10001 {} +`
touches only drifted files, so a normal boot is a cheap scan. It then re-execs itself through
`setpriv --reuid=10001 --regid=10001 --clear-groups --no-new-privs`. `setpriv` is part of
util-linux, which is Essential on Debian bookworm, so it is already in the slim base. Migrations and
uvicorn then run unprivileged. Python is called from `/app/.venv/bin` (prepended to `PATH`) rather
than through `uv run`, so no uv cache or `HOME` is needed for the non-root user. Every
`docker compose exec app` in scripts and docs gains `-u evertold`, so ad-hoc commands stop
creating root-owned files. Sidecars stay root: root can read and write 10001's files, and SQLite
running as root chowns any `-wal`/`-shm` it creates to the database file's owner. Rejected: `USER` in the
Dockerfile plus a one-off host `chown`, because the next root-run restore would break it again.

## Implementation Steps
**Model profile:** 1 opus · 3 sonnet · 0 haiku

### Step 1 — Unprivileged user and privilege-dropping entrypoint
**Model:** opus — deploy-breaking if wrong; privilege drop and file-ownership invariants
1. `c:\Users\localuser\dev\evertold\Dockerfile`, final stage, after `WORKDIR /app`:
   ```dockerfile
   # The app never runs as root (BACKLOG #43). Fixed ids so ownership on the bind-mounted
   # ./data is stable across rebuilds; entrypoint.sh repairs drift (restores and sidecars
   # write as root) and then drops to this user before anything else runs.
   RUN groupadd --system --gid 10001 evertold \
    && useradd --system --uid 10001 --gid 10001 --home-dir /nonexistent --no-create-home \
       --shell /usr/sbin/nologin evertold
   ENV PATH="/app/.venv/bin:${PATH}"
   ```
   Leave the `FROM ...@sha256:` pins from phase 5 untouched. `/app` stays root-owned and
   world-readable: the app writes nothing there. Verify by grepping `backend/src` for writes under
   `static_dir` or `Path(__file__)`. If one exists, stop and report it rather than chown `/app`.
   Confirm that `/app/.venv/bin/python` and `/app/.venv/bin/uvicorn` exist in the built image with
   `docker compose build app && docker compose run --rm --entrypoint sh app -c "ls /app/.venv/bin/python /app/.venv/bin/uvicorn && command -v setpriv"`.
2. `c:\Users\localuser\dev\evertold\scripts\entrypoint.sh`. Keep the existing comment header and
   extend it, then:
   ```sh
   set -e
   APP_UID=10001
   APP_GID=10001
   if [ "$(id -u)" = "0" ]; then
       # Repair, don't assume: Litestream, the backup sidecar, host-side restores and older
       # root `compose exec` calls can all leave root-owned files in /data. Only drifted
       # files are touched, so a normal boot is a quick scan, not a rewrite.
       mkdir -p "${EVERTOLD_DATA_DIR:-/data}"
       find "${EVERTOLD_DATA_DIR:-/data}" -xdev \( ! -user "$APP_UID" -o ! -group "$APP_GID" \) \
           -exec chown "$APP_UID:$APP_GID" {} +
       exec setpriv --reuid="$APP_UID" --regid="$APP_GID" --clear-groups --no-new-privs \
           -- sh "$0" "$@"
   fi
   python -m evertold.ops.migrate
   exec uvicorn evertold.main:app --host 0.0.0.0 --port 8000
   ```
   Keep any flags or environment lines the current file has beyond the two commands, and diff
   carefully. The `id -u` branch also lets the image run unchanged under a compose `user:` override.
3. Invariants to state in the entrypoint comment:
   - The uid is the contract. Changing it means a one-time chown of every deployed `./data`,
     which the next start does automatically.
   - Nothing writes to `/data` before the chown.
   - `--no-new-privs` blocks setuid escalation afterwards.
   - The healthcheck (`python -c urllib...` in `docker-compose.yml`) runs as root through exec.
     It is read-only, so it is left alone.

### Step 2 — Run ad-hoc container commands as the app user
**Model:** sonnet — mechanical replacement across named call sites
Replace `exec -T app uv run --no-sync python` with `exec -T -u evertold app python` in:
`scripts/nas-checkpoint.ps1` (line ~125), `scripts/restore-drill.sh` (lines ~251, 258, 263, 292,
415, 421, 450), and `docs/ops/CHECKPOINTS.md` (lines ~71, 96). Run
`grep -rn "exec .*app\b.*uv run\|uv run --no-sync" scripts docs justfile ops` and convert every
remaining in-container `uv run --no-sync` the same way. Host-side `uv run` in `justfile` recipes
that run outside docker stays as it is. Leave the read-only health probes (`nas-deploy.ps1:278`,
`nas-update.sh:201`, `nas-checkpoint.ps1:168`) unchanged, but make sure their `python` still
resolves: the base image's `/usr/local/bin/python`, or the venv's via `PATH`. Either works.

### Step 3 — Ops tests
**Model:** sonnet — extends named test files
- Update every assertion in `backend/tests/test_ops_*.py` that pins the old `uv run --no-sync`
  strings to the new form.
- Add to `backend/tests/test_ops_deploy_scripts.py`. These are pure text checks, `ops` marker as the file's peers:
  - `test_runtime_image_creates_unprivileged_user`: the final stage of `Dockerfile` contains `useradd` with
    `--uid 10001`.
  - `test_entrypoint_drops_privileges_before_running_python`: in `scripts/entrypoint.sh` the
    `setpriv --reuid=` line comes before the first `python -m evertold.ops.migrate` line, and the file
    contains `--no-new-privs`.
  - `test_no_root_exec_of_app_python_in_scripts`: no `exec -T app ` followed by `python -m` or
    `uv run` anywhere in `scripts/*.sh`, `scripts/*.ps1` or `docs/ops/*.md` (health-probe
    `python -c` excluded).
- If `docker` is available, which `test_ops_compose.py` already detects with a skip marker, add
  `test_app_container_runs_as_10001`: build, `docker compose run --rm app sh -c "id -u"` with the
  real entrypoint, so the drop is exercised. The entrypoint re-execs with `"$@"`, so plan the override
  accordingly. If that is awkward, start the stack and use `docker compose exec app sh -c 'cat /proc/1/status | grep ^Uid'`
  and expect `10001`. Skip cleanly without docker.

### Step 4 — Docs and backlog
**Model:** sonnet — doc edit
- `docs/ops/SECURITY.md`: new `## The app runs unprivileged` section covering uid 10001, the
  start-time chown, why sidecars stay root, and the `-u evertold` rule for ad-hoc exec.
- `docs/ARCHITECTURE.md` deploy section: one sentence plus a pointer to that section.
- `docs/ops/UPDATE.md` (or the NAS deploy doc, `grep -ln "nas-deploy" docs/ops`): one note. The first
  deploy after this change chowns `./data`, which can take a few seconds on a large attachment
  store, and needs no manual step.
- `c:\Users\localuser\dev\evertold\docs\BACKLOG.md`: remove #43 from `## Open`, add its closing
  paragraph (dependabot, audit, pins from phase 5; non-root here; `uv` still in the runtime image
  but no longer invoked, which is deferred). If `## Open` then holds only #27, rewrite its intro paragraph
  to say items 28–43 are all closed.

## Tests
| Test | Setup | Expected |
|---|---|---|
| `test_runtime_image_creates_unprivileged_user` | read `Dockerfile` | `useradd` with `--uid 10001` in the final stage |
| `test_entrypoint_drops_privileges_before_running_python` | read `scripts/entrypoint.sh` | `setpriv --reuid=` precedes `python -m evertold.ops.migrate`; `--no-new-privs` present |
| `test_no_root_exec_of_app_python_in_scripts` | scan scripts/docs | zero matches |
| `test_app_container_runs_as_10001` (docker-gated) | build + run | uid 10001; `/data` files owned 10001 |
| existing `test_ops_*` | updated strings | pass |

## Verification
- `just check-fast`
- `just test-api-ops` (required: touches `scripts/`, `ops/`, `Dockerfile`, deploy docs)
- `just compose-check`
- `just smoke`: the stack comes up healthy. Then `docker compose exec app sh -c 'grep ^Uid /proc/1/status'`
  shows `10001` in every field, and `docker compose exec -u evertold app python -m evertold.ops.manifest write /data/smoke-manifest.json`
  succeeds.
- `just drill`: the restore drill passes end to end. It restores as root into a fresh data dir, and
  the app must still start and write.
- After merge (human, NAS): run `just nas-deploy`. Check `docker compose ... exec app sh -c 'grep ^Uid /proc/1/status'` → 10001,
  publish one entry from a device, confirm Litestream and restic both stay green on the Steward's
  backup screen the next morning, and run `just ckpt-nas-list` to confirm checkpoint exec still works.
  Rollback if the app will not start: `git revert` this phase's commit and `just nas-deploy`. The
  ownership change does no harm under a root process.
