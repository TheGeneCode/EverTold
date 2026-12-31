# Plan: PC transcription, phase 4: the installer script

## Notes for future plans (from phase 3)
- Keep `--managed-python --python 3.13`: without a pin uv can pick 3.15, where `onnxruntime` has no
  wheel and the install fails (seen 2026-12-30).
- `check`'s busy advice tells the user to edit `settings.json` and "run the install command again":
  an update must keep that file, and its values must be strings.
- `setup --if-needed` asks again when given `--url`, `--model` or `--compute-type`.
- An accepted `setup` or `check` counts as a Transcriber contact on the server, so the "nobody is
  coming" warning can be up to 36 hours late when the background task then never runs.

## Phase Context
Phase 4 of 5. Strategy: `plans/pc-transcription-worker/strategy-pc-transcription-worker.md`.
Phases 1-3 built the worker package in `worker/transcriber`: extras `engine` and `cuda`, the console
program `evertold-transcriber` (`setup [--if-needed]`, `check`, `--version`) and the windowless
`evertold-transcriberw`. State lives in `%LOCALAPPDATA%\evertold-transcriber`. This phase adds the
one script that installs, updates, inspects and removes it.
Run after `pc-transcription-worker-phase-03.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>`: it resumes from its
checkpoint.

## Context
Today the PC route is a list of commands typed into every new shell. After this phase it is
`powershell -ExecutionPolicy Bypass -File scripts/transcriber-pc.ps1`, once. The same command is the
update.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| PowerShell 5.1 rules, and why native stderr ends a script | `scripts/lib/NasConfig.ps1::Invoke-NasNative` (comment) |
| Running a `.ps1` under test; `_squash` for wrapped output | `backend/tests/test_nas_checkpoint_script.py` |
| Parse check for scripts | `backend/tests/test_ops_deploy_scripts.py::test_deploy_scripts_parse` (`_LIB_SCRIPTS`) |
| List of `ops` test modules | `backend/tests/test_pytest_markers.py::_OPS_MODULES` |

## Approach
One script with switches, so there is one name to remember. It works for the signed-in user and
needs no administrator rights. The environment is built outside the checkout from `uv.lock`, so
half-finished work in the repository never runs. Rejected: `uv tool install`, which does not follow
the lockfile.

Facts measured on Windows PowerShell 5.1:
- `schtasks.exe /Query ... *> $null` for a missing task **throws** under
  `$ErrorActionPreference = 'Stop'`. Use a function that sets `Continue` locally.
- `uv sync` without `--reinstall-package` keeps the old code when the version is unchanged.
- `& 'C:\path\tool'` without an extension finds `tool.exe` or `tool.cmd`. The tests rely on this.
- `Get-ScheduledTask` can fail when any task on the PC is damaged; do not use it.

## Implementation Steps
**Model profile:** 1 opus · 2 sonnet · 0 haiku

### Step 1 — `scripts/transcriber-pc.ps1`
**Model:** opus — stop, replace and restart order; a mistake leaves a PC without a worker
Windows PowerShell 5.1, ASCII only (5.1 misreads UTF-8 without a byte order mark). Comment-based help
with one `.PARAMETER` entry per switch.
```powershell
[CmdletBinding()]
param([switch]$Setup, [switch]$Status, [switch]$Uninstall)

$ErrorActionPreference = 'Stop'
$Task = 'EvertoldTranscriber'
$StateDir = Join-Path $env:LOCALAPPDATA 'evertold-transcriber'
$EnvDir = Join-Path $StateDir 'env'
$ScriptsDir = Join-Path $EnvDir 'Scripts'
# No extension: PowerShell finds the .exe, and the tests can put a .cmd there.
$Console = Join-Path $ScriptsDir 'evertold-transcriber'
$Windowless = Join-Path $ScriptsDir 'evertold-transcriberw.exe'
$LogFile = Join-Path $StateDir 'logs\worker.log'
$Project = Join-Path (Split-Path -Parent $PSScriptRoot) 'worker\transcriber'

# For commands that may fail. Under 'Stop', 5.1 turns their first stderr line into an exception.
function Invoke-Quiet([scriptblock]$Command) {
    $ErrorActionPreference = 'Continue'
    & $Command *> $null
    return $LASTEXITCODE
}
```
Functions:
- `Assert-NvidiaDriver`: when `Test-Path -LiteralPath (Join-Path $env:SystemRoot 'System32\nvml.dll')`
  is false, throw: this PC has no NVIDIA graphics card, or its driver is missing or very old; nothing
  was downloaded; "Choose where it runs" in `docs/ops/TRANSCRIPTION.md` lists the other ways. It is
  the file the worker itself loads. The card's age and memory are judged later, by `setup`.
- `Test-Task`: `(Invoke-Quiet { schtasks.exe /Query /TN $Task }) -eq 0`.
- `Get-WorkerProcess`: `Get-Process` entries whose `Path` starts with `"$EnvDir\"` (ordinal, ignore
  case; `-ErrorAction SilentlyContinue`; skip entries without a `Path`).
- `Stop-Worker`: when the task exists, `schtasks.exe /End` through `Invoke-Quiet`. Wait up to 10
  seconds for `Get-WorkerProcess` to be empty, then `Stop-Process -Force` what is left. If there was
  anything to stop, wait 2 seconds more: the model process notices that its parent is gone and ends
  itself, but it runs from uv's Python folder, so its path does not show it is ours.
- `Start-Worker`: `schtasks.exe /Run /TN $Task`, throw on a non-zero code. Wait up to 10 seconds for
  `Get-WorkerProcess`; none: throw and name `$LogFile`.
- `Install-Package`: set `$env:UV_PROJECT_ENVIRONMENT = $EnvDir`, clear `$env:VIRTUAL_ENV`, restore
  both in `finally`. With `$ErrorActionPreference = 'Continue'` run
  `uv sync --locked --no-dev --no-editable --extra engine --extra cuda --reinstall-package evertold-transcriber --managed-python --python 3.13 --project $Project`
  and throw on a non-zero code.
- `Register-Worker`:
  ```powershell
  $user = "$env:USERDOMAIN\$env:USERNAME"
  $action = New-ScheduledTaskAction -Execute $Windowless -WorkingDirectory $StateDir
  $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
  $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
  # A zero time limit means no limit. Batteries: the task may start on them, because the worker
  # itself waits for mains power; Task Scheduler would not start it again when the plug returns.
  $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
      -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
      -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
  Register-ScheduledTask -TaskName $Task -Action $action -Trigger $trigger -Principal $principal `
      -Settings $settings -Description 'Evertold: writes down voice recordings' -Force | Out-Null
  ```

Main part:
- More than one switch: throw.
- `-Uninstall`: `Stop-Worker`; delete the task if it exists (`schtasks.exe /Delete /TN $Task /F`,
  throw on failure); `Remove-Item -LiteralPath $StateDir -Recurse -Force` if it exists. Say that the
  program, the saved token, the model and the log are gone, and that recordings on the server are
  untouched. It needs neither `uv` nor `git`.
- `-Status`: say whether the task exists and whether a worker process runs. If installed, `& $Console
  check` and the last 5 lines of `$LogFile`. Exit 0 only when it is running and `check` returned 0.
- Default and `-Setup`:
  1. `Assert-NvidiaDriver`, before anything else: the packages are over 1 GB, and nobody should
     install tools for a PC that cannot do this. Then: `uv` or `git` not found by `Get-Command`:
     throw, naming the missing one and its `winget install` command (`astral-sh.uv`, `Git.Git`).
     `git` is needed because one locked dependency comes from git.
  2. `$hadTask = Test-Task`; `Stop-Worker`.
  3. `Install-Package`, then **at script level, not inside a function** (so that the questions reach
     the console): `& $Console setup --if-needed`, or `& $Console setup` with `-Setup`. Throw on a
     non-zero code.
  4. `Register-Worker`; `Start-Worker`.
  5. Print `& $Console --version`, the log path, and that it now starts at every sign-in.

  Put 3 in `try`/`catch`. On an error with `$hadTask`, run `schtasks.exe /Run` through
  `Invoke-Quiet` so that the previous worker comes back if it still can, then rethrow. Without
  `$hadTask`, register nothing: a PC that failed its setup gets no background task. Say that
  `-Uninstall` removes what was downloaded, because `setup` can refuse a card only after the download.

### Step 2 — Tests
**Model:** sonnet — follow the named harness
New `backend/tests/test_transcriber_pc_script.py` with `pytestmark = pytest.mark.ops`, skipped when
`powershell` is not on `PATH`. Add it to `_OPS_MODULES`, and `scripts/transcriber-pc.ps1` to
`_LIB_SCRIPTS` in `test_ops_deploy_scripts.py` (the parse check; the `_SCRIPTS` checks are about NAS
parameters).

Harness: `powershell -NoProfile -ExecutionPolicy Bypass -Command "<fakes>; & '<script>' <switches>; exit $LASTEXITCODE"`
with `LOCALAPPDATA` set to `tmp_path`. PowerShell functions win over programs and cmdlets, so the
fakes are functions named `uv`, `git`, `schtasks.exe`, `Register-ScheduledTask`, `Get-Process`,
`Stop-Process`, `Start-Sleep` and `Test-Path`. The last one answers for `nvml.dll` as the test chooses
(present by default, so the tests pass on a PC without a card) and hands every other path to
`Microsoft.PowerShell.Management\Test-Path`. Each appends its arguments to one log file and sets
`$global:LASTEXITCODE`. The fake `uv` also writes `env\Scripts\evertold-transcriber.cmd`, which logs
its arguments and exits with a code the test chooses. **No test may reach the real Task Scheduler:**
assert in the harness that the fakes were defined before the script ran.

### Step 3 — Repository guards
**Model:** sonnet — one-line edits
Run `backend/tests/test_pytest_markers.py` and `backend/tests/test_ops_deploy_scripts.py`; fix what
the new files need. `docs/DEVELOPMENT.md`: if it lists the repository's scripts, add this one.

## Tests
| Test | Setup | Expected |
|---|---|---|
| `test_first_install_order` | no task | log order: `uv sync`, `setup --if-needed`, register, `/Run` |
| `test_update_stops_before_replacing` | task exists | `/End` before `uv sync`; `/Run` last |
| `test_uv_flags` | install | `--locked`, `--no-editable`, `--reinstall-package evertold-transcriber`, `--managed-python`, both extras |
| `test_failed_setup_registers_nothing` | setup exits 1, no task | non-zero exit, no register, no `/Run`; the output names `-Uninstall` |
| `test_no_nvidia_driver_downloads_nothing` | `nvml.dll` missing, task exists | non-zero exit; no `uv`, no `/End`; the output names `TRANSCRIPTION.md` |
| `test_uninstall_and_status_need_no_driver` | `nvml.dll` missing | neither gives the driver message |
| `test_failed_update_starts_the_old_worker_again` | task exists, `uv` exits 1 | `/Run` logged, non-zero exit |
| `test_setup_switch_asks_again` | `-Setup` | `setup` without `--if-needed` |
| `test_uninstall_removes_everything` | state folder with `token.txt`; task exists | `/Delete`, folder gone, exit 0 |
| `test_uninstall_twice_is_fine` | nothing installed | exit 0 |
| `test_status_exit_code` | running / not running / `check` exits 1 | 0 / 1 / 1 |
| `test_missing_uv_names_the_fix` | `Get-Command` fake hides `uv` | message with `winget`, nothing stopped |
| `test_task_definition_has_no_token` | install | register arguments hold neither a token nor a flag |

## Verification
- `just check-fast`
- `just test-api-ops`
- On a Windows PC with an NVIDIA card, against a local dev server with a token, from a normal
  (not administrator) Windows PowerShell window: run the script with no switches. Expect the
  questions on screen, hidden token input, and a running worker. Run it again as an update: no
  questions. Change one log text in `worker/transcriber/src` without a version change, update, and
  find the new text in the log. Run `-Status`, then `-Uninstall`: no task, folder or process is left.
- End only the worker process in Task Manager and wait two minutes. Task Scheduler's "restart on
  failure" is not proven for this case. If the worker does not come back, say so in the phase 5
  docs (it starts again at the next sign-in); do not build more for it.
