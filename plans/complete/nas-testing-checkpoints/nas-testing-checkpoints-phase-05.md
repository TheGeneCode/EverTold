# Plan: NAS Testing Loop & State Checkpoints — Phase 5: Checkpoint transport to and from the NAS

## Notes for future plans (from phase 4)

- **The CLI's exit codes and output are the contract to script against**: `python -m
  evertold.checkpoint {save,restore,list,delete,enable,disable,show}` returns `0`/`1` and
  every expected refusal prints a plain-English message to stderr (never a traceback) —
  phase 5's transfer scripts can `set -e`/check `$LASTEXITCode` on it directly. `list --json`
  and `show` both serialize through the same `evertold.checkpoint.meta.to_json` call, so their
  field set is identical: `name`, `created_at`, `schema_revision`, `sha256`, `db_bytes`,
  `counts`, `note`, `source_host`, `git_commit`, `format_version`.
- **The restore lock-probe is local-process-only and cannot see a containerized app**: phase 4's
  `_probe_database_unlocked` (in `checkpoint/__main__.py`) opens a `BEGIN EXCLUSIVE` against the
  db file in the *same* process/host as the CLI. On the NAS this only ever detects another
  process on that same host with the file open — it has no way to know the app container is up
  unless it's stopped there too. This phase's own plan text already anticipates this ("with the
  app container stopped around every restore, which is the one thing the local probe cannot do
  for itself") — confirmed correct by phase 4's implementation, not just phase 5's assumption.
- **A failure during the actual file swap now surfaces as `RefusedToRestoreError`, not a raw
  `OSError`**: `checkpoint/store.py::restore()`'s WAL/SHM-unlink-then-swap block is wrapped in
  `try/except OSError`, converted to a `CheckpointError` subclass whose message names the
  `_pre-restore-*` auto-checkpoint if one was taken first (found during phase 4 QA — an idle
  reader holding the db file open on Windows could crash past the probe's own check with an
  unhandled traceback; fixed so the CLI's single `except CheckpointError` wrapper still catches
  it cleanly). Phase 5's transfer/verification path should expect this same failure shape
  (clean stderr message, exit 1) rather than needing its own OS-error handling.
- **The CLI's reported `_pre-restore-*` undo name is a best-effort lookup, not a captured
  return value**: `_cmd_restore` finds it by listing checkpoints newest-first *after* the
  restore completes, because `checkpoint.restore()` doesn't return the name it generated
  internally. If phase 5 parses this name out of CLI stdout to reference it later (e.g. to pull
  it down as an undo fixture), be aware it can misreport in the edge case where `restore()`
  skipped its own auto-save entirely (no prior db file) and an older `_pre-restore-*` from a
  previous restore is still on disk.
- **Checkpoint files live at `<EVERTOLD_CHECKPOINT_DIR or data_dir>/checkpoints/<name>/
  {db.sqlite,meta.json}`** and are excluded from the restic off-site backup on purpose
  (`ops/backup/restic-backup.sh`) — phase 5's NAS-side transport is the only path a checkpoint
  ever leaves the host it was taken on.

## Notes for future plans (from phase 2)

- **Any new or edited `.ps1` file must stay pure ASCII** (no em dash, no `§`, no smart
  quotes). Windows PowerShell 5.1's `[Parser]::ParseFile()` has no BOM to detect encoding
  from on a plain-ASCII-looking file (matching the existing `scripts/demo.ps1` convention,
  which also carries no BOM), and misreads UTF-8 multibyte sequences as cp1252 — this
  silently corrupts the token stream into a bogus "Missing closing '}'" parse error that
  only surfaces via `test_deploy_scripts_parse`-style syntax tests, not at a glance. Use
  `--` for an em dash, spell out words instead of `§`/curly quotes.
- **`nas-deploy.ps1` fails closed on an unconfirmed outcome**, not just an explicit
  `"failed"` result: an unreadable/malformed status file or an unrecognized status value
  now exits 1 rather than falling through to "the health check passed so it's probably
  fine" — a live-but-stale container answers a liveness check identically to a freshly
  deployed one, so liveness alone can never stand in for confirmation. Phase 5's own
  transfer-verification path (digest-mismatch refusal on a truncated `db.sqlite`) should
  hold to the same principle: an unconfirmed/ambiguous result is a failure, not a warning.

## Phase Context

Phase 5 of 5. Phase 2 established the ssh/scp channel to the NAS and its connection parameters;
phase 4 gave checkpoints a CLI and `just` recipes that work on the dev box. This phase closes the
loop: take a checkpoint *on the NAS* (where alpha testers are actually using the app), pull it
home to reproduce a bug locally, and push a curated fixture back up — with the app container
stopped around every restore, which is the one thing the local probe cannot do for itself.

Run after `nas-testing-checkpoints-phase-02.md` and `nas-testing-checkpoints-phase-04.md` are
complete and their tests pass.
Strategy index: `plans/nas-testing-checkpoints/strategy-nas-testing-checkpoints.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Connection params + env-var defaults + the `$authOpts` / `$scpOpts` / `$sshOpts` split | `scripts/nas-deploy.ps1`, `scripts/sync-env-to-nas.ps1` (phase 2) |
| `scp` on DSM: `-O`, `-P` for scp vs `-p` for ssh, `IdentitiesOnly=yes` | `C:\Users\localuser\dev\personal-agents\scripts\sync-env-to-nas.ps1` |
| The checkpoint CLI this drives inside the container | `python -m evertold.checkpoint` (phase 4) |
| The compose `-f` pair that must be named explicitly on the NAS | `scripts/nas-update.sh`, `justfile` recipe `prod-rebuild` |
| Where checkpoints land on the NAS host filesystem | `<repo>/data/checkpoints/` (bind-mounted to `/data/checkpoints` in the container) |
| Recipe style and PowerShell invocation under `sh` | `justfile` recipes `demo`, `nas-deploy` |
| The runbook this phase extends | `docs/ops/CHECKPOINTS.md` (phase 4) |

## Approach

One PowerShell script with verb subcommands, `scripts/nas-checkpoint.ps1`, rather than four
scripts — the connection setup, the compose invocation and the error reporting are identical
across all of them, and splitting them would mean four copies of the `$authOpts` block. It reuses
phase 2's parameter shape verbatim so a single set of `EVERTOLD_NAS_*` variables configures every
NAS-touching script in the repo.

Two asymmetries matter. First, checkpoint *operations* run inside the container
(`docker compose exec -T app python -m evertold.checkpoint ...`) because that is where the package
and its dependencies live — DSM has no `uv`. Second, checkpoint *files* are copied from the host
path `<repo>/data/checkpoints/<name>/`, not out of the container, because the bind mount already
exposes them and `scp` cannot reach inside a container anyway.

Restore on the NAS stops the app container first and starts it after. That is not belt-and-braces
on top of phase 4's lock probe — it is the actual fix, and the probe is the fallback. A running
uvicorn holds the database file open, and a rename underneath it produces a server serving a file
that no longer exists, which fails in confusing ways minutes later rather than immediately.

Rejected: an HTTP endpoint for checkpoint operations. It would need auth, a flag gate, and a
place in the Steward UI — that is the deferred admin-panel follow-up, not this phase, and ssh is
already the trusted channel that deploys code to this machine.

## Implementation Steps

### Step 1 — `scripts/nas-checkpoint.ps1`, connection plumbing and dispatch

**Model:** sonnet — a new file whose parameter block and helpers are lifted from a named phase-2 script, fully specified here.

New file `scripts/nas-checkpoint.ps1`.

```powershell
<#
.SYNOPSIS
    Save, restore, list, push and pull Evertold test-state checkpoints on the NAS.
.DESCRIPTION
    Checkpoint operations run inside the app container (that is where the package lives);
    checkpoint files are copied from the NAS host's bind-mounted <repo>/data/checkpoints.
    See docs/ops/CHECKPOINTS.md.
.EXAMPLE
    .\scripts\nas-checkpoint.ps1 -Action list
.EXAMPLE
    .\scripts\nas-checkpoint.ps1 -Action save -Name beta-2 -Note "after the invite bug repro"
.EXAMPLE
    .\scripts\nas-checkpoint.ps1 -Action pull -Name beta-2
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet("list", "save", "restore", "delete", "push", "pull", "enable")]
    [string]$Action,
    [string]$Name,
    [string]$Note,
    [switch]$Overwrite,
    [switch]$Force,
    [switch]$All,
    # ...the same five connection params as scripts/nas-deploy.ps1, with the same
    # EVERTOLD_NAS_* environment-variable defaults. Copy the block verbatim.
)
$ErrorActionPreference = "Stop"
```

Shared setup, mirroring phase 2:

- `$RepoRoot = Split-Path -Parent $PSScriptRoot`
- `$authOpts`, `$sshOpts = $authOpts + @("-p", "$Port")`, `$scpOpts = $authOpts + @("-O", "-P", "$Port")`
  (keep the comment about DSM's disabled SFTP subsystem).
- `$RemoteCheckpoints = "$RepoDir/data/checkpoints"`.
- `$LocalCheckpoints  = Join-Path $RepoRoot "backend\data\checkpoints"` — but resolve it from
  `EVERTOLD_CHECKPOINT_DIR` / `EVERTOLD_DATA_DIR` when either is set in the environment or the
  repo-root `.env`, using the same `^\s*([A-Za-z0-9_]+)\s*=\s*(.*)$` parse phase 2's
  `sync-env-to-nas.ps1` already uses. Hardcoding `backend\data` would silently write into the
  wrong place for anyone who has moved their data dir.
- `function Invoke-Nas([string]$Cmd)` — `& ssh @sshOpts "${User}@${NasHost}" $Cmd`, throwing on a
  non-zero `$LASTEXITCODE` with the command echoed.
- `function Invoke-Ckpt([string]$CkptArgs)` — the container invocation, with the explicit `-f`
  pair so `docker-compose.override.yml` is never merged on the NAS:
  ```
  cd $RepoDir && docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T app python -m evertold.checkpoint $CkptArgs
  ```
  `-T` is required: there is no TTY on a scripted ssh channel and without it `exec` fails.
- `function Assert-Name` — throw a clear error when `-Name` is missing for an action that needs
  it (everything except `list` and `enable`).

Dispatch with a `switch ($Action)`; each branch is Step 2 or 3.

### Step 2 — The remote-operation verbs: `list`, `save`, `enable`, `delete`, `restore`

**Model:** opus — the restore branch stops and restarts the family's app container; the ordering and the failure handling decide whether a failed restore leaves the app down.

- **`list`** — `Invoke-Ckpt ("list" + $(if ($All) { " --all" }))`, output passed through verbatim.
- **`enable`** — `Invoke-Ckpt "enable"`. Print a red warning first and require `-Force` to
  proceed: marking the NAS instance as disposable is exactly the setting that lets a later
  restore overwrite it. During alpha/beta that is correct and intended; after real families are
  on it, it is not. Make the operator type the flag.
- **`save`** — `Invoke-Ckpt ("save $Name" + note/overwrite flags)`. Quote `$Note` for the remote
  shell: build the argument as `--note '<escaped>'` with single quotes and `'` → `'\''`
  replacement, so a note containing spaces or an apostrophe (which family-facing notes will) does
  not split into extra arguments or break the command.
- **`delete`** — `Invoke-Ckpt "delete $Name"`.
- **`restore`** — the sequence, with the container stopped around it:

  1. Confirm the checkpoint exists remotely first (`Invoke-Ckpt "show $Name"`); fail before
     stopping anything if it does not. Never take the family's app down to discover a typo.
  2. Print what is about to happen and, unless `-Force`, prompt for confirmation with
     `$PSCmdlet.ShouldContinue(...)` — or a plain `Read-Host` comparison against the checkpoint
     name, which is the stronger pattern here because it makes the operator name the target.
     Skip the prompt entirely when `-Force` is set, so the script stays usable non-interactively.
  3. `Invoke-Nas "cd $RepoDir && docker compose -f docker-compose.yml -f docker-compose.prod.yml stop app"`.
  4. Run the restore **outside** the stopped container — `exec` cannot work on a stopped service,
     so use `run --rm` instead:
     ```
     docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm --entrypoint "" app python -m evertold.checkpoint restore <name> --force
     ```
     `--entrypoint ""` bypasses `scripts/entrypoint.sh` (which runs the migration gate and then
     uvicorn); this container exists only to run one command. `--force` is correct here: the
     interactive confirmation in step 2 is the guard, the lock probe is meaningless in a
     throwaway container, and the pre-restore auto-checkpoint still happens regardless — phase 3
     makes that unconditional.
  5. **Restart the app in a `finally`**, so a failed restore never leaves the family's instance
     down: `... start app`. Then poll health the way phase 2's `nas-deploy.ps1` does
     (`exec -T app curl -fsS http://localhost:8000/api/health`) and report `journal_mode` and
     `schema_revision`.
  6. Report the `_pre-restore-*` name the restore printed — the undo — as the last thing on
     screen before the health line.

### Step 3 — The transport verbs: `push` and `pull`

**Model:** sonnet — well-specified file movement, with verification steps that a named test covers.

Both directions move a whole checkpoint directory (two files) and then verify, rather than
trusting scp's exit code alone — a truncated `db.sqlite` is exactly the failure mode phase 3's
digest check exists to catch, and catching it at transfer time is better than at restore time.

- **`push`** (dev box → NAS):
  1. Assert `$LocalCheckpoints\$Name\meta.json` and `db.sqlite` exist; throw naming
     `just ckpt-list` if not.
  2. `Invoke-Nas "mkdir -p '$RemoteCheckpoints/$Name'"`.
  3. `& scp @scpOpts "$LocalCheckpoints\$Name\db.sqlite" "$LocalCheckpoints\$Name\meta.json" "${User}@${NasHost}:$RemoteCheckpoints/$Name/"`
     — both files in one scp invocation, one connection.
  4. Verify: `Invoke-Ckpt "show $Name"` and confirm it returns `0`. That runs phase 3's
     `read_meta` inside the container, so a corrupt `meta.json` surfaces immediately. Then
     compare the remote `sha256sum` of `db.sqlite` against the local file's hash
     (`Get-FileHash -Algorithm SHA256`) — case-insensitive compare, and throw with both values
     on a mismatch.
  5. Print the follow-up command: `just ckpt-nas-restore <name>`.

- **`pull`** (NAS → dev box):
  1. `Invoke-Ckpt "show $Name"` first, so a missing name fails cleanly.
  2. `New-Item -ItemType Directory -Force "$LocalCheckpoints\$Name"` — note the `-Force` here is
     directory creation and is safe; **never** use `New-Item -Force` on a file (it truncates).
  3. Refuse to overwrite an existing local checkpoint of the same name unless `-Overwrite`;
     when overwriting, rename the existing directory aside to `_replaced-<name>-<stamp>` first,
     matching phase 3's own overwrite semantics so the two paths behave the same way.
  4. `& scp @scpOpts "${User}@${NasHost}:$RemoteCheckpoints/$Name/db.sqlite" "${User}@${NasHost}:$RemoteCheckpoints/$Name/meta.json" "$LocalCheckpoints\$Name\"`
  5. Verify locally with `python -m evertold.checkpoint show <name>` run through
     `uv --directory backend run` — same reasoning as push, in the other direction. Compare the
     downloaded file's `Get-FileHash` against the `sha256` recorded in the pulled `meta.json`.
  6. Print the follow-up: `just ckpt-restore <name>`.

Both verbs print a one-line summary with the transferred size, so a 12-byte "file" from a failed
transfer is visible without reading further.

### Step 4 — `justfile` recipes

**Model:** haiku — mechanical additions matching the shape established in phases 2 and 4.

Append after phase 4's `ckpt-show` recipe:

```just
# --- Checkpoints on the NAS -------------------------------------------------------------
# Same checkpoints, on the family NAS. Operations run inside the app container; the files
# live in <repo>/data/checkpoints on the NAS host. See docs/ops/CHECKPOINTS.md.

# List the checkpoints saved on the NAS.
ckpt-nas-list *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/nas-checkpoint.ps1 -Action list {{args}}

# Snapshot the NAS instance's current state under a name. Safe while the app is running.
ckpt-nas-save name *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/nas-checkpoint.ps1 -Action save -Name {{name}} {{args}}

# Revert the NAS instance to a named checkpoint. STOPS the app container for the duration and
# starts it again afterwards, even if the restore fails. Prompts unless -Force.
ckpt-nas-restore name *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/nas-checkpoint.ps1 -Action restore -Name {{name}} {{args}}

# Copy a local checkpoint up to the NAS (verifies the digest after transfer).
ckpt-push name *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/nas-checkpoint.ps1 -Action push -Name {{name}} {{args}}

# Copy a NAS checkpoint down to the dev box, to reproduce a tester's state locally.
ckpt-pull name *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/nas-checkpoint.ps1 -Action pull -Name {{name}} {{args}}
```

### Step 5 — Extend `docs/ops/CHECKPOINTS.md` with the NAS section

**Model:** haiku — a documentation section whose content is specified below.

Add a `## Checkpoints on the NAS` section after the local workflow, containing:

1. **The alpha/beta loop, as a sequence.** Deploy (`just nas-deploy`) → `just ckpt-nas-save baseline`
   before testers touch it → testers use the app → a bug appears → `just ckpt-nas-save bug-repro --note "..."`
   → `just ckpt-pull bug-repro` → `just ckpt-restore bug-repro` locally and debug against the exact
   state → fix, deploy, `just ckpt-nas-restore baseline` to give testers a clean slate.
2. **A one-time setup note:** `just ckpt-nas-list` works immediately, but restore on the NAS needs
   the instance marked disposable once —
   `powershell -File scripts/nas-checkpoint.ps1 -Action enable -Force`. Say plainly that this must
   be **removed before any real family's data is on the instance**, and how (run the CLI's
   `disable` in the container, or `rm <repo>/data/.testing-instance` on the host).
3. **What restore costs.** The app is down for the length of the restore (seconds). Anyone using
   the app at that moment sees an error and a retry works. Not something to do while a tester is
   mid-entry — and, because the PWA holds an offline outbox, an in-flight draft on a tester's
   phone will still sync afterwards, into a database that may no longer expect it. Point at
   `docs/ARCHITECTURE.md`'s sync section and note the honest consequence: a restore can turn a
   tester's unsynced draft into a conflict copy. That is the system working as designed, and it
   is the reason to announce a restore rather than surprise people with one.
4. **The no-`just` fallback.** The exact `docker compose ... exec -T app python -m evertold.checkpoint ...`
   command to run over plain ssh, for when the dev box is not to hand.
5. **Doing it without the tunnel.** Nothing here goes through Cloudflare; it is all ssh on the
   LAN. If the NAS is not reachable, that is an ssh/LAN problem, not a tunnel problem — a
   distinction worth one line, since every other failure with this app is a tunnel problem.

## Tests

Transport needs a live NAS, so the automated layer is a script-contract test and the real
assurance is the manual drill. Both are required; the drill is the deliverable.

| Test name | Setup | Expected result |
|---|---|---|
| `test_nas_checkpoint_script_parses` (in `backend/tests/test_ops_deploy_scripts.py`) | PowerShell parser over `scripts/nas-checkpoint.ps1` | 0 parse errors; skipped when `powershell` is absent |
| `test_nas_checkpoint_uses_explicit_compose_files` | Read the script as text | Every `docker compose` occurrence is followed by `-f docker-compose.yml -f docker-compose.prod.yml`; no bare `docker compose` — the same tunnel-only invariant phase 1 guards |
| `test_nas_checkpoint_exec_uses_dash_T` | Read the script as text | Every `compose ... exec` includes `-T` (a scripted ssh channel has no TTY) |
| `test_nas_checkpoint_restarts_app_in_finally` | Read the script as text | A `start app` appears inside a `finally` block |
| `test_nas_checkpoint_has_no_crlf_dependency` | Read the script as text | No `bash`/`sh` heredocs that would carry CRLF into a remote shell |
| `test_justfile_exposes_nas_ckpt_recipes` | Read `justfile` | `ckpt-nas-list`, `ckpt-nas-save`, `ckpt-nas-restore`, `ckpt-push`, `ckpt-pull` defined |
| Manual: remote list | `just ckpt-nas-list` | Prints the NAS's (initially empty) checkpoint table via the container |
| Manual: remote save | `just ckpt-nas-save baseline --note "before alpha"` | Succeeds while the app keeps serving; `<repo>/data/checkpoints/baseline/` exists on the host |
| Manual: pull + local restore | `just ckpt-pull baseline`, then `just ckpt-restore baseline` | Digest verified on arrival; local instance shows the NAS's data; browser signed in as the NAS's Steward |
| Manual: push + remote restore | `just ckpt-save fixture-1` locally, `just ckpt-push fixture-1`, `just ckpt-nas-restore fixture-1` | App stops, restores, starts; health check green; the tunnel hostname shows the pushed fixture |
| Manual: truncated transfer is caught | `scp` a deliberately truncated `db.sqlite` up, then `just ckpt-nas-restore` | Refused with the digest-mismatch message from phase 3; the NAS's live database is untouched |
| Manual: failed restore still restarts the app | `just ckpt-nas-restore <name-with-a-bad-schema-revision>` | Restore refuses, **and the app container is running afterwards** — the `finally` assertion, live |
| Manual: typo does not stop the app | `just ckpt-nas-restore nope` | Fails before any `stop app`; `docker compose ps` shows the app never went down |

Shared fixture path: `backend/tests/conftest.py`. The automated tests read files from the repo
root and need no fixture; extend the existing `backend/tests/test_ops_deploy_scripts.py` from
phase 2 rather than adding a new module.

## Verification

```
cd backend && uv run pytest tests/test_ops_deploy_scripts.py -x -q
cd backend && uv run pytest -x -q -n auto
cd backend && uv run ruff check src tests alembic && uv run ruff format --check src tests alembic
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/nas-checkpoint.ps1 -Action list
```

Then the manual drills against the real NAS, in this order — the last three are the ones that
matter, because they are the failure paths:

1. `just ckpt-nas-list` → `just ckpt-nas-save baseline` → `just ckpt-pull baseline` → `just ckpt-restore baseline`
2. `just ckpt-save fixture-1` → `just ckpt-push fixture-1` → `just ckpt-nas-restore fixture-1`
3. The typo drill (`ckpt-nas-restore nope` must not stop the app)
4. The truncated-transfer drill
5. The failed-restore drill (app must be running afterwards)

Finish with `just check` and `just check-ops` on the Docker host, then hand off to the
qa-boundary-tester agent per the user-global workflow.
