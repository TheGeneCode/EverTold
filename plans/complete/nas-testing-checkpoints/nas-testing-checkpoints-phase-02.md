# Plan: NAS Testing Loop & State Checkpoints — Phase 2: Dev-box deploy toolkit

## Phase Context

Phase 2 of 5. Phase 1 made the NAS-side updater safe to schedule and gave it a status file.
This phase builds the Windows side: an `.env` sync so secrets reach the NAS checkout without a
manual scp, and a push-button `just nas-deploy` that syncs, ssh's in, runs the updater, and does
not return until `/api/health` answers — so "is it up yet?" stops being a question.

Strategy index: `plans/nas-testing-checkpoints/strategy-nas-testing-checkpoints.md`.
Run after `nas-testing-checkpoints-phase-01.md` is complete.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| scp-to-Synology, the hard-won details (`-O`, `-P` vs `-p`, `IdentitiesOnly`, batched `chmod`) | `~\dev\personal-agents\scripts\sync-env-to-nas.ps1` |
| Repo PowerShell conventions: `$ErrorActionPreference`, `$RepoRoot`, `Wait-ForUrl`, `$LASTEXITCODE` | `scripts/demo.ps1` |
| How a `just` recipe invokes a PowerShell script (recipes run under `sh`) | `justfile` recipe `demo` |
| The updater this phase drives remotely, and its status file | `scripts/nas-update.sh` (phase 1) |
| Env keys that must exist on the NAS | `.env.example` |
| Where the deploy runbook lives | `docs/ops/UPDATE.md`, `docs/ops/DEPLOY.md` |

## Approach

`sync-env-to-nas.ps1` is a direct adaptation of the `personal-agents` original, simplified:
Evertold is a single app, so there is no `apps/*/.env` discovery loop — just the repo-root
`.env`, plus a warning when required keys are missing from it. `nas-deploy.ps1` composes that
sync with an ssh invocation of phase 1's `scripts/nas-update.sh`, then reads back
`deploy-status.json` and the deployed commit so the terminal shows a real outcome rather than a
silent exit code. Connection settings are parameters with defaults overridable from the
environment, so the NAS host/port/key never has to be typed and is never committed.

Rejected: a Windows Task Scheduler job that deploys on a timer from the dev box. The NAS-side
schedule from phase 1 already covers unattended deploys, and duplicating it on a machine that
sleeps would produce two racing deployers.

## Implementation Steps

### Step 1 — `scripts/sync-env-to-nas.ps1`

**Model:** sonnet — a new file closely modeled on the named `personal-agents` original, with a `-DryRun` backstop.

New file `scripts/sync-env-to-nas.ps1`. Start from the `personal-agents` original and change:

Parameters (all with defaults, each overridable by an `EVERTOLD_NAS_*` environment variable so
the values never need to be typed or committed):

```powershell
[CmdletBinding()]
param(
    [string]$NasHost = $(if ($env:EVERTOLD_NAS_HOST) { $env:EVERTOLD_NAS_HOST } else { "<nas-host>" }),
    [int]$Port       = $(if ($env:EVERTOLD_NAS_PORT) { [int]$env:EVERTOLD_NAS_PORT } else { <ssh-port> }),
    [string]$User    = $(if ($env:EVERTOLD_NAS_USER) { $env:EVERTOLD_NAS_USER } else { "<nas-user>" }),
    [string]$KeyPath = $(if ($env:EVERTOLD_NAS_KEY)  { $env:EVERTOLD_NAS_KEY }  else { "$HOME\.ssh\nas_ed25519" }),
    [string]$RepoDir = $(if ($env:EVERTOLD_NAS_REPO) { $env:EVERTOLD_NAS_REPO } else { "/volume1/docker/evertold/repo" }),
    [switch]$DryRun
)
$ErrorActionPreference = "Stop"
```

Body:

1. `$RepoRoot = Split-Path -Parent $PSScriptRoot` (same as `demo.ps1`).
2. Guard: `scp` on PATH, else `throw "scp not found on PATH. Install the OpenSSH client (Windows optional feature)."`.
   Warn (do not throw) when `$KeyPath` is missing — ssh falls back to a password prompt.
3. **Preflight the local `.env`.** Throw if `$RepoRoot\.env` does not exist. Then read it and
   warn for each of these keys that is absent or empty — these are the ones whose absence breaks
   the NAS stack rather than degrading it:
   `CLOUDFLARE_TUNNEL_TOKEN`, `EVERTOLD_PUBLIC_BASE_URL`, `EVERTOLD_SMTP_HOST`.
   Parse with a simple `^\s*([A-Za-z0-9_]+)\s*=\s*(.*)$` regex over the file's lines, skipping
   `#` comments. Do **not** print any value — this file is secrets end to end.
4. Additionally warn, loudly, if `EVERTOLD_PUBLIC_BASE_URL` still points at `localhost` or a
   `192.168.` address: on the NAS it must be the tunnel hostname, or every claim link the family
   receives is dead. This is the single most likely deploy mistake and it fails silently.
5. Copy `$RepoRoot\.env` to `${User}@${NasHost}:$RepoDir/.env` with
   `$scpOpts = $authOpts + @("-O", "-P", "$Port")`, where `$authOpts` is
   `@("-i", $KeyPath, "-o", "IdentitiesOnly=yes")` when the key exists, else empty.
   Keep the original's comment explaining `-O` (DSM's sshd has the SFTP subsystem disabled).
6. **Always** `chmod 600` the copied file in one ssh call — `$sshOpts = $authOpts + @("-p", "$Port")`,
   note lowercase `-p` for ssh and no `-O`. `/volume1/docker` is world-readable on DSM and this
   file holds the tunnel token, which is the entire ingress (`docs/ops/DEPLOY.md` §4).
7. `-DryRun` prints what would be copied and the chmod, and touches nothing.
8. Exit 1 on any failure, with a coloured `[ERR]` line, matching the original's reporting shape.

### Step 2 — `scripts/nas-deploy.ps1`

**Model:** opus — the health-gate and status-readback logic decides whether a deploy is reported as succeeded, and getting that wrong reintroduces exactly the silent-stale-deploy failure phase 1 fixed.

New file `scripts/nas-deploy.ps1`.

```powershell
[CmdletBinding()]
param(
    # ... the same five connection params as Step 1, same env-var defaults ...
    [switch]$SkipEnv,      # do not sync .env first
    [switch]$Force,        # clear the deploy stamp so the updater always rebuilds
    [switch]$Logs,         # tail the stack's logs after a successful deploy
    [string]$Branch = "main"
)
```

Flow:

1. `$ErrorActionPreference = "Stop"`; `$RepoRoot = Split-Path -Parent $PSScriptRoot`.
2. **Warn on unpushed work.** `git rev-parse HEAD` locally and
   `git rev-parse "origin/$Branch"`; if they differ, print a yellow warning naming both short
   shas — the NAS deploys `origin/$Branch`, never the working tree, and deploying a commit you
   have not pushed is the second most common mistake after a stale `PUBLIC_BASE_URL`.
   Also warn if `git status --porcelain` is non-empty. Warn only; never block.
3. Unless `-SkipEnv`, invoke `scripts/sync-env-to-nas.ps1` with the same connection params
   splatted through; throw on a non-zero `$LASTEXITCODE`.
4. Build `$sshOpts = $authOpts + @("-p", "$Port")` and a helper
   `function Invoke-Nas([string]$Cmd) { & ssh @sshOpts "${User}@${NasHost}" $Cmd }`.
5. With `-Force`: `Invoke-Nas "rm -f /volume1/docker/evertold/.deployed_commit"`.
6. Run the updater and stream its output live:
   `Invoke-Nas "sh $RepoDir/scripts/nas-update.sh 2>&1"`.
   Capture `$LASTEXITCODE`. Note phase 1's updater already logs to `update.log`; `2>&1` here is
   about seeing it happen in this terminal.
7. **Read the outcome back, and trust the status file over the exit code.** Fetch
   `Invoke-Nas "cat /volume1/docker/evertold/deploy-status.json"`, `ConvertFrom-Json` it, and
   report:
   - `result` `ok` → green `Deployed <short-sha>`;
   - `noop` → cyan `Already up to date at <short-sha> — nothing rebuilt`;
   - `failed` → red, print `detail`, print the last 40 lines of `update.log`
     (`Invoke-Nas "tail -40 /volume1/docker/evertold/update.log"`), and `exit 1`.
   Wrap the parse in try/catch: a missing or unparseable status file falls back to the ssh exit
   code and says so, rather than throwing a PowerShell parse error over a real deploy result.
   **A zero exit code with `result: "failed"` must still exit 1** — never report a green deploy
   off the exit code alone.
8. Confirm health independently of the updater's own gate, so a stale `deploy-status.json` from
   a previous run cannot be mistaken for this one's:
   `Invoke-Nas "docker compose -f $RepoDir/docker-compose.yml -f $RepoDir/docker-compose.prod.yml exec -T app curl -fsS --max-time 5 http://localhost:8000/api/health"`.
   Parse the JSON and print `journal_mode` and `schema_revision` — the two fields
   `docs/ops/UPDATE.md` §5 already tells a human to eyeball.
9. With `-Logs`, finish with `Invoke-Nas "cd $RepoDir && docker compose -f docker-compose.yml -f docker-compose.prod.yml logs -f --tail 100"`
   (blocks until Ctrl-C — say so in the help text).
10. Comment-based help block at the top (`.SYNOPSIS` / `.DESCRIPTION` / `.EXAMPLE` ×3), matching
    `demo.ps1` and the `personal-agents` original.

### Step 3 — `justfile` recipes

**Model:** sonnet — small but non-mechanical: the argument-forwarding shape and the comments carry the reasoning.

Append to `justfile`, after the existing `prod-down` recipe. Recipe bodies run under `sh`
(`set windows-shell := ["sh", "-c"]`), so PowerShell scripts are launched the way `demo` does.

```just
# Copy the local .env to the NAS checkout (and chmod 600 it — /volume1/docker is
# world-readable on DSM and that file holds the tunnel token). Run this after changing any
# secret; `nas-deploy` does it for you. Args pass through: `just nas-env -DryRun`
nas-env *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/nas-deploy.ps1 -SkipDeploy {{args}}

# Push-button deploy: sync .env, run the NAS updater over ssh, then report the real outcome
# from deploy-status.json and a live health check. Exits non-zero on a failed deploy, so this
# is safe to chain. `just nas-deploy -Force` clears the deploy stamp and rebuilds regardless.
nas-deploy *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/nas-deploy.ps1 {{args}}

# Tail the NAS stack's logs from here, without ssh'ing in by hand. Ctrl-C to stop.
nas-logs *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/nas-deploy.ps1 -SkipEnv -LogsOnly {{args}}
```

This requires two extra switches on `nas-deploy.ps1` beyond Step 2's list — add them there:
`-SkipDeploy` (sync `.env` and stop) and `-LogsOnly` (skip sync and update, go straight to the
log tail). Both are trivial early-return branches; keep them adjacent to the `-SkipEnv` handling
so the four switches read as one group, and reject the nonsense combination
`-SkipDeploy -LogsOnly` with a clear `throw`.

### Step 4 — Document the connection settings

**Model:** haiku — `.env.example` and README edits with fully specified content.

1. Append a block to `.env.example`. Per the user-global rule, **the comment goes on the line
   above the key, never inline** — dotenv parsers take everything after `=` as the value:

   ```
   # --- NAS deploy (dev box only; read by scripts/nas-deploy.ps1, never by the app) ---
   # These are consumed by PowerShell, not by the backend, and have no EVERTOLD_ prefix
   # collision with Settings. Leave them unset to use the script defaults.
   # LAN address or hostname of the NAS
   EVERTOLD_NAS_HOST=<nas-host>
   # SSH port DSM listens on
   EVERTOLD_NAS_PORT=<ssh-port>
   # DSM account with docker permissions
   EVERTOLD_NAS_USER=<nas-user>
   # Path to the private key half; the public half goes in DSM's authorized_keys
   EVERTOLD_NAS_KEY=~\.ssh\nas_ed25519
   # Where the deploy clone lives on the NAS
   EVERTOLD_NAS_REPO=/volume1/docker/evertold/repo
   ```

2. In `docs/ops/UPDATE.md`, fill in the "Push-button from the dev box" row of the routes table
   phase 1 added: link it to a new short section documenting `just nas-deploy`, `just nas-deploy -Force`,
   `just nas-env`, and `just nas-logs`, plus the one-time setup (generate `nas_ed25519`, append the
   public half to `~/.ssh/authorized_keys` on the NAS, `chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys`
   — DSM refuses key auth on loose permissions, silently falling back to a password prompt).

3. In `README.md`, add `just nas-deploy` / `just nas-env` / `just nas-logs` to whatever recipe
   list already documents `just demo` and `just prod-*`, one line each.

### Step 5 — Guard the scripts with a syntax + contract test

**Model:** haiku — mechanical, and the assertions are named exactly.

Add `backend/tests/test_ops_deploy_scripts.py`, using the same repo-root path helper
`test_ops_compose.py` already uses:

- `test_deploy_scripts_exist` — both `scripts/sync-env-to-nas.ps1` and `scripts/nas-deploy.ps1` exist.
- `test_deploy_scripts_parse` — parse each with
  `powershell -NoProfile -Command "[System.Management.Automation.Language.Parser]::ParseFile('<path>', [ref]$null, [ref]$errs); exit $errs.Count"`
  via `subprocess.run`, asserting return code 0. **Skip the test** (`pytest.mark.skipif`) when
  `shutil.which("powershell")` is None, so the suite still passes on the NAS and in CI on Linux.
- `test_nas_deploy_does_not_hardcode_secrets` — the two scripts contain no line matching
  `(?i)(token|password|secret)\s*=\s*["'][^"']{8,}` . Connection defaults (host, port, user) are
  fine; a literal credential is not.
- `test_justfile_exposes_nas_recipes` — `justfile` text contains `nas-deploy:` , `nas-env:` and
  `nas-logs:`.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_deploy_scripts_exist` | Repo root resolved as in `test_ops_compose.py` | Both `.ps1` files present |
| `test_deploy_scripts_parse` | `powershell` on PATH; parse each script | 0 parse errors; skipped when PowerShell is absent |
| `test_nas_deploy_does_not_hardcode_secrets` | Read both scripts as text | No literal token/password/secret assignment |
| `test_justfile_exposes_nas_recipes` | Read `justfile` | `nas-deploy`, `nas-env`, `nas-logs` recipes defined |
| Manual: dry-run env sync | `just nas-env -DryRun` | Lists `.env → /volume1/docker/evertold/repo/.env` and the chmod; copies nothing |
| Manual: missing-key warning | Temporarily blank `CLOUDFLARE_TUNNEL_TOKEN` in `.env`, `just nas-env -DryRun` | Warns by key name; prints no value |
| Manual: localhost base-url warning | Set `EVERTOLD_PUBLIC_BASE_URL=http://localhost:8000`, `just nas-env -DryRun` | Loud warning that claim links will be dead on the NAS |
| Manual: happy-path deploy | Push a trivial commit, `just nas-deploy` | Syncs, rebuilds, prints `Deployed <sha>` plus `journal_mode: wal` and a `schema_revision`; exit 0 |
| Manual: no-op deploy | Immediately re-run `just nas-deploy` | `Already up to date at <sha> — nothing rebuilt`; no rebuild in the output; exit 0 |
| Manual: failed deploy surfaces | Push a commit that fails to build, `just nas-deploy` | Red failure, `detail` printed, last 40 log lines shown, **exit 1** |
| Manual: unpushed-commit warning | Commit locally without pushing, `just nas-deploy` | Yellow warning naming local and `origin/main` shas; proceeds anyway |

Shared fixture path: `backend/tests/conftest.py` (no fixture needed — these read files from the
repo root).

## Verification

```
cd backend && uv run pytest tests/test_ops_deploy_scripts.py tests/test_ops_compose.py -x -q
cd backend && uv run ruff check src tests alembic && uv run ruff format --check src tests alembic
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/nas-deploy.ps1 -SkipDeploy -DryRun
just nas-env -DryRun
```

Then the manual happy-path, no-op, and failed-deploy drills against the real NAS. The
failed-deploy drill is the one that matters most — it is the assertion that `just nas-deploy`
can never report success over a stale image.
