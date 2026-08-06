# Plan: Demo / Test Environment Seeder — Phase 3: One-Command Launcher

## Notes for future plans (from Phase 2)

- The manifest's `"counts"` key (when `--json` is used) is a flat `dict[str, int]` with exactly
  these keys: `entries`, `trashed_entries`, `conflict_copies`, `prompts`, `life_facts`,
  `bulk_entries`. `bulk_entries` is only meaningful when `--bulk N` was passed with `N > 0`; a
  launcher echoing counts should treat it as optional/zero rather than assume it's always
  present with a nonzero value.
- `write_manifest`/`print_report` only add the counts block when explicitly passed a `counts`
  dict — omitting the argument (as any caller other than `__main__.main()` currently does)
  produces a manifest with no `"counts"` key at all, not a `null` one. Don't assume its
  presence without checking.
- `--bulk N` is now fully wired (Phase 1 accepted-and-ignored it). It always runs *last*, after
  entries/prompts, so bulk filler never becomes a fan-out/follow-up target.

## Phase Context

Phase 3 of 3. Phases 1 and 2 delivered `python -m evertold.demo_seed`, which wipes and rebuilds
the local database, seeds the full cast and content matrix, prints a persona table and writes a
JSON manifest.
This phase adds the wrapper that makes it one command: `just demo` seeds, starts the API and the
Vite dev server, waits for both to answer, and opens the browser already signed in as a chosen
persona; `just demo-stop` tears the servers down. It also documents the whole thing in the README.
Run this after `demo-seed-phase-02.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `plans/demo-seed/strategy-demo-seed.md` for stack decisions and the full architecture tree.

## Context

Seeding is only two thirds of the job: you still have to start two servers in two terminals and
paste a claim link. This phase collapses that into `just demo` and hands the browser a live
session on the way out, so testing a change is one command from a cold start.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The seeder and its flags | `backend/src/evertold/demo_seed/__main__.py` — `--reset/--no-reset --force --bulk N --json PATH --base-url URL` |
| Manifest the launcher reads | written by `backend/src/evertold/demo_seed/report.py::write_manifest`; keys `base_url`, `steward.{display_name,password,login_url}`, `personas[].{key,display_name,role,claim_url}`, `counts` |
| API launch line to mirror | `justfile` recipe `dev-api` — `cd backend && EVERTOLD_PUBLIC_BASE_URL=http://localhost:5173 uv run uvicorn evertold.main:app --reload --port 8000` |
| Web launch line to mirror | `justfile` recipe `dev-web` — `cd frontend && npm run dev` |
| Health endpoint to poll | `backend/src/evertold/api/health.py` → `GET /api/health` |
| Existing script conventions | `scripts/compose-smoke.sh`, `scripts/nas-update.sh` (bash, Linux/NAS); this is the Windows dev-box counterpart |
| Env var reference table to extend | `README.md` (the `EVERTOLD_*` table around lines 95–100) |

## Approach

A single `scripts/demo.ps1` owns the whole sequence, and the justfile recipes are one-line
shims into it — the justfile runs under `sh -c` (`set windows-shell := ["sh", "-c"]`), which
cannot poll a health endpoint or manage detached Windows processes cleanly. The two servers are
launched as detached PowerShell windows so their logs stay readable and `--reload` still works;
their PIDs go into `.demo/pids.json` and `-Stop` kills each process **tree** with `taskkill /T`,
because killing the host window alone would orphan the uvicorn and node children. The script
targets **Windows PowerShell 5.1**: no `&&`/`||`, no ternary, no `??`, no `-AsHashtable`.

Rejected alternatives: a Python launcher using `subprocess.Popen` (works, but loses the separate
log windows that make a failing dev server obvious), and running both servers as background jobs
in one console (interleaved output, and `--reload` restarts become unreadable).

## Implementation Steps

### Step 1 — `scripts/demo.ps1` (new)
**Model:** opus — process-tree teardown and the readiness race are the two things that fail silently if done casually.

```powershell
<#
.SYNOPSIS
  Stand up a complete local Evertold demo: fresh database, seeded family, both servers,
  browser signed in.
#>
[CmdletBinding()]
param(
    [string]$Persona = "marjorie",
    [int]$Bulk = 0,
    [switch]$NoBrowser,
    [switch]$Force,
    [switch]$Stop
)
```

`$ErrorActionPreference = "Stop"` at the top.

Path constants:

```powershell
$RepoRoot   = Split-Path -Parent $PSScriptRoot
$DemoDir    = Join-Path $RepoRoot ".demo"
$Manifest   = Join-Path $DemoDir "personas.json"
$PidFile    = Join-Path $DemoDir "pids.json"
$ApiUrl     = "http://localhost:8000"
$WebUrl     = "http://localhost:5173"
```

**`-Stop` path** (handle first, then `return`):

- If `$PidFile` does not exist: write `"Nothing to stop."` and return.
- `$pids = Get-Content $PidFile -Raw | ConvertFrom-Json` (a PSCustomObject in 5.1, not a
  hashtable — access `$pids.api` / `$pids.web`).
- For each of `$pids.api`, `$pids.web`: `taskkill /PID $id /T /F 2>$null` inside
  `try { } catch { }` so an already-dead PID is not fatal. `/T` is required — it kills the
  child uvicorn/node under the PowerShell host window.
- `Remove-Item $PidFile -Force`; print `"Demo servers stopped."`.

**Normal path**, in order:

1. `New-Item -ItemType Directory -Force $DemoDir | Out-Null`.
2. **Stop anything already running** — call the same teardown logic as `-Stop` (factor it into
   a `function Stop-DemoServers` so there is one implementation), so a second `just demo`
   replaces the previous run rather than fighting it for port 8000.
3. **Seed.** Build the argument list, then invoke:
   ```powershell
   $seedArgs = @("run", "python", "-m", "evertold.demo_seed", "--json", $Manifest, "--base-url", $WebUrl)
   if ($Force) { $seedArgs += "--force" }
   if ($Bulk -gt 0) { $seedArgs += @("--bulk", "$Bulk") }
   Push-Location (Join-Path $RepoRoot "backend")
   try { & uv @seedArgs; if ($LASTEXITCODE -ne 0) { throw "Seeding failed (exit $LASTEXITCODE)." } }
   finally { Pop-Location }
   ```
   Do not redirect the seeder's stderr (`2>&1`) — in 5.1 that wraps native stderr lines in
   ErrorRecords and would turn ordinary log output into a spurious failure.
4. **Start the API**:
   ```powershell
   $apiCmd = "cd '$RepoRoot\backend'; " +
             "`$env:EVERTOLD_PUBLIC_BASE_URL='$WebUrl'; " +
             "uv run uvicorn evertold.main:app --reload --port 8000"
   $api = Start-Process powershell -PassThru -ArgumentList "-NoExit", "-NoProfile", "-Command", $apiCmd
   ```
   `EVERTOLD_COOKIE_SECURE` stays at its default `1`: browsers treat `http://localhost` as a
   secure context, so the `Secure` session cookie is accepted. (It has to come off only for the
   LAN-IP recipes — see the `dev-api-lan` comment in the justfile.)
5. **Start the web server** the same way with `cd '$RepoRoot\frontend'; npm run dev`.
6. `@{ api = $api.Id; web = $web.Id } | ConvertTo-Json | Set-Content $PidFile -Encoding utf8`.
7. **Wait for readiness** via a shared helper:
   ```powershell
   function Wait-ForUrl([string]$Url, [int]$TimeoutSeconds = 90) {
       $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
       while ((Get-Date) -lt $deadline) {
           try {
               $r = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3
               if ($r.StatusCode -eq 200) { return $true }
           } catch { }
           Start-Sleep -Milliseconds 500
       }
       return $false
   }
   ```
   Poll `"$ApiUrl/api/health"` then `$WebUrl`. If either times out: print which one, tell the
   caller to check that server's window, and `exit 1` **without** killing the windows — the
   error message on screen is the diagnostic.
8. **Open the browser** unless `-NoBrowser`:
   ```powershell
   $data = Get-Content $Manifest -Raw | ConvertFrom-Json
   if ($Persona -eq "steward") {
       $target = $data.steward.login_url
   } else {
       $match = $data.personas | Where-Object { $_.key -eq $Persona }
       if ($null -eq $match) {
           Write-Warning "No persona '$Persona'. Known: $(($data.personas.key) -join ', ')"
           $target = $WebUrl
       } else {
           $target = $match.claim_url
       }
   }
   Start-Process $target
   ```
9. **Print the summary**: the seeded counts from `$data.counts`, the Steward credentials, the
   full persona list with claim URLs, and the two reminders that matter —
   *"Each claim link is single-use; re-run `just demo` for fresh ones"* and
   *"Open a second persona in a private window — one browser holds one session."*
   Finish with `"Stop both servers with: just demo-stop"`.

### Step 2 — `justfile` recipes
**Model:** haiku — three mechanical recipes in an established file, verified by running them.

Add below the existing `dev-web-lan` recipe, each with a comment in the file's established voice:

```just
# One-command demo environment: wipe the local database, seed a whole family (Steward,
# two Journalers, four Viewers, entries in every share/trash/draft state, a full prompt
# pile), start both servers, and open the browser already signed in. Local testing only —
# every password and claim link it prints is public by construction.
# Args pass straight through: `just demo -Persona ruth -Bulk 200`
demo *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/demo.ps1 {{args}}

# Re-seed only: wipe and rebuild the demo data without touching running servers. Useful
# when a test run has dirtied the data but the dev servers are still fine.
demo-seed *args:
    cd backend && uv run python -m evertold.demo_seed --json ../.demo/personas.json --base-url http://localhost:5173 {{args}}

# Stop the servers `just demo` started.
demo-stop:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/demo.ps1 -Stop
```

### Step 3 — `.gitignore` and `README.md`
**Model:** haiku — documentation and one ignore line, fully specified.

`.gitignore` — add under the existing "App data (never commit journals)" block:

```
# Demo environment scratch (claim tokens, PIDs)
/.demo/
```

`README.md` — add a `## Demo environment` section immediately after the existing dev/run
instructions and before the env-var table. Content:

- The one-liner: `just demo`, and what it does in five bullets (wipe → migrate → seed → launch →
  open browser signed in).
- A table of the cast: each persona, their role, what makes them interesting to test
  (Ruth = default audience + a narrow one; Alan = both journals; Dana = a grant with **no**
  default-audience membership, so she is the "grant alone isn't enough" case; Sam = Harold's
  journal only).
- The Steward credentials — `"Demo Steward"` / `demo-password` — under a bold
  **Local testing only** warning: these are public by construction and the seeder must never be
  pointed at a real instance.
- The safety note: `--reset` refuses to touch a database without the `.demo-seed` marker, and
  always renames to `evertold.db.pre-demo-reset.bak` rather than deleting.
- The one-browser-one-session caveat and the single-use nature of claim links.
- `just demo-seed -- --bulk 200` for search/paging volume, and `just demo-stop`.

Also add two rows to the existing `EVERTOLD_*` env-var table — or, if the seeder introduces no
new env vars (it sets `EVERTOLD_PUBLIC_BASE_URL` itself), add a one-line note under the table
pointing at the new section instead. Check before writing; do not invent variables.

Finally, extend the existing `EVERTOLD_DEV_SEED` row's description with a sentence distinguishing
the two fixtures: the boot hook is a single-person fixture for the API; `just demo` is the
multi-person environment for hands-on testing.

### Step 4 — Verify the script parses and the recipes resolve
**Model:** haiku — running two documented commands and reading their output.

PowerShell has no linter in this repo, so verify syntax explicitly with the 5.1 tokenizer:

```powershell
$errs = $null
[void][System.Management.Automation.PSParser]::Tokenize((Get-Content scripts/demo.ps1 -Raw), [ref]$errs)
$errs.Count    # must be 0
```

And confirm the recipes are visible and well-formed:

```powershell
just --list
```

## Tests

No new automated tests — this phase adds no Python. The manifest contract the launcher depends on
is already pinned by `test_manifest_shape` in `backend/tests/test_demo_seed.py` (phase 1); if
`report.py` changes shape, that test fails before the launcher does. The verification below is a
manual smoke, which is the appropriate level for a developer-only launcher.

If `write_manifest` gained a `counts` key in phase 2 and `test_manifest_shape` was not extended,
extend it now to assert `counts` is present — the launcher reads it in Step 1.9.

## Verification

```powershell
# Syntax + recipe discovery
powershell -NoProfile -Command "$e=$null; [void][System.Management.Automation.PSParser]::Tokenize((Get-Content scripts/demo.ps1 -Raw),[ref]$e); $e.Count"
just --list

# The real thing, from a cold start
just demo
```

Expected, in order:

1. Seeder output: backup path (if a prior demo database existed), `Migrated to head`,
   `Reservoir loaded (N prompts)`, the seeded counts, the persona table.
2. Two new PowerShell windows appear — uvicorn on `:8000`, Vite on `:5173`.
3. The script reports both healthy within ~30s.
4. The default browser opens `http://localhost:5173/join#<marjorie-token>` and lands on the
   Journaler home, signed in as Marjorie Hale, with entries and a "today's question" visible.

Then:

```powershell
just demo -Persona ruth -NoBrowser     # re-seed + relaunch, no browser
just demo-stop                          # both windows close
```

Confirm after `just demo-stop` that ports 8000 and 5173 are free:

```powershell
Get-NetTCPConnection -LocalPort 8000,5173 -ErrorAction SilentlyContinue
```

(no output = both released, i.e. `taskkill /T` reached the grandchildren).

Finally, the full gate:

```powershell
cd backend; uv run pytest -x -q
cd backend; uv run ruff check src tests; uv run ruff format --check src tests
```
