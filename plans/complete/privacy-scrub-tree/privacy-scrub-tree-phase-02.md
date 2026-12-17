## Phase Context
Phase 2 of 3 (strategy: `plans/privacy-scrub-tree/strategy-privacy-scrub-tree.md`). Phase 1
built `scripts/privacy_scan.py` / `just privacy-scan` and the human filled the untracked
`.publish-denylist`; its baseline hit list is below (added by phase 1, Step 4). This phase
scrubs HEAD to **0 hits**: NAS scripts lose their literal host/user defaults (with a `.env`
fallback), `.env.example` gets placeholders, the vendored sibling-repo toolkit is deleted, and
plans/docs are scrubbed. Hooks/CI come in phase 3, so commits here are not yet gated.
Run after `privacy-scrub-tree-phase-01.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes
from its checkpoint.

**Never write a private value into a tracked file. Never `cat`/Read/grep `.publish-denylist`
or `.env`** (the `.env` read is also blocked by permission rules). Refer to values by
description: "the LAN IP default", "the NAS account default", "the non-standard SSH port
default", "the sibling repo name", "the OS user name". Replacement text must be neutral
(`nas.local`, `your-nas-user`, `a sibling project`, `<nas-host>`).

### Baseline from phase 1

Entry numbers = line numbers in the local `.publish-denylist`. Several entries are common given
names, so expect many false positives to triage by hand; regenerate the full list with `just privacy-scan`.
HEAD: 422 locations, 2607 hits. Top 30 by hit count:

- backend/tests/test_search_api.py (content) - 101 hits, entries #26,#28
- backend/tests/test_api_attachments.py (content) - 71 hits, entries #26,#28
- backend/tests/test_notifications.py (content) - 42 hits, entries #28
- frontend/src/lib/viewer/viewerShell.svelte.test.ts (content) - 42 hits, entries #28
- backend/tests/test_mail_asked.py (content) - 38 hits, entries #28
- backend/tests/test_mail_context.py (content) - 36 hits, entries #28
- frontend/src/lib/search/local.test.ts (content) - 36 hits, entries #28
- plans/complete/18 - remove-people/remove-people-phase-04.md (content) - 35 hits, entries #11,#26,#28
- frontend/src/lib/viewer/askPage/family.svelte.test.ts (content) - 33 hits, entries #28
- plans/complete/ask-edit-withdraw/ask-edit-withdraw-phase-02.md (content) - 33 hits, entries #11,#28
- backend/tests/test_viewer_asks.py (content) - 31 hits, entries #21,#28
- frontend/src/lib/viewer/askPage/composer.svelte.test.ts (content) - 29 hits, entries #28
- backend/tests/test_answer_audience.py (content) - 28 hits, entries #28
- frontend/src/lib/viewer/asks.test.ts (content) - 28 hits, entries #28
- backend/tests/test_mail_digest.py (content) - 27 hits, entries #28
- frontend/e2e/ux-rules.spec.ts (content) - 27 hits, entries #28
- frontend/src/lib/boot/identity.test.ts (content) - 27 hits, entries #28
- backend/tests/test_notifications_asked.py (content) - 26 hits, entries #28
- plans/complete/18 - remove-people/remove-people-phase-01.md (content) - 26 hits, entries #11
- frontend/src/lib/strings.ts (content) - 25 hits, entries #26,#28,#32
- plans/complete/mvp/08 - viewer-experience/viewer-experience-phase-05.md (content) - 25 hits, entries #28
- frontend/e2e/viewer-family-loop.spec.ts (content) - 24 hits, entries #28
- plans/complete/mvp/08 - viewer-experience/viewer-experience-phase-01.md (content) - 24 hits, entries #28
- docs/UX-AUDIT.md (content) - 22 hits, entries #26,#28
- frontend/src/lib/viewer/feed.test.ts (content) - 22 hits, entries #28
- frontend/src/lib/journaler/entryDisplay.test.ts (content) - 21 hits, entries #26,#28
- frontend/src/lib/journaler/journalerShell.svelte.test.ts (content) - 21 hits, entries #28
- frontend/src/lib/reactions/sentences.test.ts (content) - 21 hits, entries #32
- backend/tests/test_mail_worker.py (content) - 20 hits, entries #28
- frontend/src/lib/viewer/feedPage.svelte.test.ts (content) - 20 hits, entries #28

- HEAD by entry: #11=441, #21=5, #26=257, #28=1823, #29=13, #31=4, #32=51, #33=13
- HISTORY by kind: author=169, committer=169, content=9930, message=14
- HISTORY by entry: #9=338, #11=529, #21=30, #26=1012, #28=8103, #29=28, #31=4, #32=177, #33=61

# Plan: Scrub HEAD of personal and infrastructure identifiers

## Context
HEAD still ships the maintainer's NAS LAN IP, NAS account name and non-standard SSH port as
script defaults, a vendored snapshot of a private sibling repo's scripts that names it
throughout, and 57 plan files with absolute paths containing the OS user name. Removing them
from HEAD now means release phase 6's history rewrite only has to fix the past, and its
"rewritten HEAD == current HEAD" check stays trivially verifiable.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| `.env` single-key parser to extract | `scripts/nas-checkpoint.ps1` `Get-LocalDataOverride` (≈ lines 77-104) |
| `.env` whole-file parser to replace | `scripts/sync-env-to-nas.ps1` ≈ lines 53-59 (`$values = @{}` loop) |
| Param blocks with literal defaults | `scripts/nas-deploy.ps1` ≈ 35-39, `scripts/nas-checkpoint.ps1` ≈ 36-40, `scripts/sync-env-to-nas.ps1` ≈ 24-28 |
| Functional PS harness (copies script into `tmp_path/scripts`, fake `ssh.cmd` shim logging the last arg to `FAKE_SSH_LOG`) | `backend/tests/test_nas_checkpoint_script.py` (`_FAKE_SSH_PS1`, `fake_bin`, `scratch_repo`, `_run_nas_checkpoint`) |
| Script parse + no-hardcoded-secret guards | `backend/tests/test_ops_deploy_scripts.py` (`_SCRIPTS`, `test_deploy_scripts_parse`) |
| `.env.example` hygiene tests | `backend/tests/test_env_example.py` (no inline comments, no duplicate keys) |
| Vendored toolkit + guard to delete | `ops/nas-canonical/` (11 files), `backend/tests/test_nas_canonical_drift.py`, `justfile` `nas-drift-accept` (≈ lines 77-80), `backend/tests/test_pytest_markers.py` `_OPS_MODULES` entry |
| Scanner | `just privacy-scan` (phase 1) |

## Approach
A dot-sourced helper `scripts/lib/NasConfig.ps1` gives all three NAS scripts one precedence
rule — explicit parameter / process env → repo-root `.env` → default or a clear error — and
absorbs the two existing `.env` parsers (zero duplication). Host and user become required
(no default), the port defaults to `22`, the Synology `/volume1/...` repo path stays as the
default (generic DSM layout, phase 5 rewords docs). The vendored toolkit is deleted rather
than neutralised: its history shows only snapshot refreshes, never a change worth porting.
Plans are scrubbed with generic regexes that contain no private value; residual hits are
fixed by hand from the masked scan output.

## Implementation Steps
**Model profile:** 0 opus · 7 sonnet · 0 haiku

### Step 1 — Shared NAS config helper
**Model:** sonnet — full snippet given; functional tests in Step 4 catch precedence mistakes.

Create `scripts/lib/NasConfig.ps1`. Must run on **Windows PowerShell 5.1** (`powershell`, which
the justfile and tests invoke): no `??`, no ternary, no `-AsHashtable`.
```powershell
# Shared by scripts/nas-deploy.ps1, nas-checkpoint.ps1 and sync-env-to-nas.ps1 (dot-sourced).
# One .env parser and one precedence rule for the EVERTOLD_NAS_* connection settings:
#   explicit -Parameter / process env  ->  repo-root .env  ->  -Default  ->  error if -Required.
# The param blocks default each parameter from $env:..., so "explicit or env" arrives as $Current.
# Windows PowerShell 5.1 compatible on purpose: the justfile runs `powershell`, not `pwsh`.

function Read-DotenvFile([string]$Path) {
    $values = @{}
    if (-not (Test-Path -LiteralPath $Path)) { return $values }
    foreach ($line in Get-Content -LiteralPath $Path) {
        if ($line -match '^\s*#') { continue }
        if ($line -match '^\s*([A-Za-z0-9_]+)\s*=\s*(.*)$') {
            $values[$Matches[1]] = $Matches[2].Trim()
        }
    }
    return $values
}

function Resolve-NasSetting {
    param(
        [string]$Current,
        [Parameter(Mandatory)][string]$Key,
        [Parameter(Mandatory)][hashtable]$Dotenv,
        [string]$Default = "",
        [switch]$Required
    )
    if (-not [string]::IsNullOrWhiteSpace($Current)) { return $Current }
    if ($Dotenv.ContainsKey($Key) -and -not [string]::IsNullOrWhiteSpace($Dotenv[$Key])) {
        return $Dotenv[$Key]
    }
    if ($Default) { return $Default }
    if ($Required) {
        throw "$Key is not set. Add it to the repo-root .env (see .env.example) or pass the matching parameter."
    }
    return ""
}
```

### Step 2 — Wire the three NAS scripts
**Model:** sonnet — mechanical edits against named line ranges; Step 4 tests cover them.

In each of `scripts/nas-deploy.ps1`, `scripts/nas-checkpoint.ps1`, `scripts/sync-env-to-nas.ps1`:
- Param block: `[string]$NasHost = $env:EVERTOLD_NAS_HOST`, `[string]$Port = $env:EVERTOLD_NAS_PORT`
  (type changes from `[int]` to `[string]` so "unset" is distinguishable; callers passing
  `-Port 22` keep working), `[string]$User = $env:EVERTOLD_NAS_USER`. Leave `$KeyPath`,
  `$RepoDir`, `$DockerBin` defaults as they are (generic). Remove the three literal fallbacks
  entirely — no private value may remain.
- Immediately after `$ErrorActionPreference = "Stop"` and the `$RepoRoot` line (move the
  `$RepoRoot` line up if needed):
  ```powershell
  . (Join-Path $PSScriptRoot "lib\NasConfig.ps1")
  $dotenv  = Read-DotenvFile (Join-Path $RepoRoot ".env")
  $NasHost = Resolve-NasSetting -Current $NasHost -Key "EVERTOLD_NAS_HOST" -Dotenv $dotenv -Required
  $User    = Resolve-NasSetting -Current $User    -Key "EVERTOLD_NAS_USER" -Dotenv $dotenv -Required
  $Port    = [int](Resolve-NasSetting -Current $Port -Key "EVERTOLD_NAS_PORT" -Dotenv $dotenv -Default "22")
  ```
  In `nas-checkpoint.ps1`, keep the existing `-Name` validation (≈ line 53) **before** this block
  so `test_*argument validation*` still sees it first.
- `nas-checkpoint.ps1`: `Get-LocalDataOverride` keeps its env-first + POSIX-path rule but reads
  the file through `$dotenv` (pass the hashtable instead of `$DotenvPath`; delete its own loop).
- `sync-env-to-nas.ps1`: replace the `$values = @{}` / `foreach` parse loop with
  `$values = Read-DotenvFile $rootEnv` (keep the "No .env found" throw before it).
- If `nas-deploy.ps1` invokes `sync-env-to-nas.ps1` / passes `-Port`, pass the resolved values.
- Header of `scripts/nas-deploy.ps1` (`.DESCRIPTION` or a comment under it): one paragraph of
  provenance: these scripts began as an adaptation of a sibling project's NAS toolkit; a
  vendored snapshot + drift test (`ops/nas-canonical/`) was retired in the public-release
  scrub because it only ever produced snapshot refreshes, never a change worth porting, and it
  embedded a private repo's name. If deploy scripts are ever shared across repos again, promote
  them to a shared library rather than vendoring a snapshot.

### Step 3 — `.env.example` placeholders
**Model:** sonnet — text edits checked by `test_env_example.py`.

In `.env.example` (`# --- NAS deploy (dev box only; ...) ---` block, ≈ lines 273-300):
- Replace the block's lead comment "Leave them unset to use the script defaults" with: the
  three NAS scripts read these from the process environment first, then from this `.env`;
  `EVERTOLD_NAS_HOST` and `EVERTOLD_NAS_USER` are required, the rest have defaults.
- `EVERTOLD_NAS_HOST=nas.local`, `EVERTOLD_NAS_PORT=22` (comment above: "SSH port; 22 unless
  you moved DSM's sshd"), `EVERTOLD_NAS_USER=your-nas-user`.
- `EVERTOLD_NAS_REPO`: keep the value; comment above becomes "Where the deploy clone lives on
  the NAS (Synology DSM layout shown; any absolute path works)".
- `RESTIC_PASSWORD_FILE` (≈ line 267): value `./secrets/restic-password`; add a comment line
  above it: `# Synology example: /volume1/docker/evertold/secrets/restic-password`.
- B2 example comment (≈ line 257): bucket becomes `b2:your-bucket-name:/`.
- No inline comments (comment on the line above), no duplicate keys.
- `git grep -n EVERTOLD_NAS_HOST -- docs README.md`: fix only factual claims that the scripts
  have a built-in host/user default; prose rewrites are release phase 5.

### Step 4 — Tests for the new precedence
**Model:** sonnet — extends a named harness.

`backend/tests/test_nas_checkpoint_script.py`:
- `scratch_repo` fixture: also `shutil.copytree(REPO_ROOT / "scripts" / "lib", scripts_dir / "lib")`.
- `_FAKE_SSH_PS1`: add `if ($env:FAKE_SSH_ARGV_LOG) { Add-Content -Path $env:FAKE_SSH_ARGV_LOG -Value ($args -join ' ') }`.
- `_run_nas_checkpoint`: after the env copy, `env.pop` `EVERTOLD_NAS_HOST/USER/PORT`, then set
  `EVERTOLD_NAS_HOST=nas.test`, `EVERTOLD_NAS_USER=tester` (fake_env can still override/remove
  them with `None`). Existing tests must stay green unchanged otherwise.
- New tests per the Tests table (use `-Action list`, which reaches ssh).

`backend/tests/test_ops_deploy_scripts.py`:
- Add `"scripts/lib/NasConfig.ps1"` to the parse coverage (a separate tuple used by
  `test_deploy_scripts_parse` if `_SCRIPTS` is also used where a lib file does not fit).
- Update the `test_nas_deploy_does_not_hardcode_secrets` docstring (defaults are no longer "fine").
- New `test_nas_scripts_have_no_literal_host_or_user_default` (pure text): for each `_SCRIPTS`
  file, the `$NasHost` / `$User` param lines contain no `else {` and no quoted literal.

### Step 5 — Remove the vendored sibling toolkit
**Model:** sonnet — deletions plus reference cleanup verified by grep.

- `git rm -r ops/nas-canonical backend/tests/test_nas_canonical_drift.py`.
- `justfile`: delete the `nas-drift-accept` recipe and its two comment lines.
- `backend/tests/test_pytest_markers.py`: drop `"test_nas_canonical_drift.py"` from `_OPS_MODULES`.
- `docs/archive/BACKLOG-2026.md`, `docs/archive/ENGINEERING-IMPROVEMENTS-2026.md`,
  `plans/complete/voice-capture-transcription/voice-capture-transcription-phase-04.md`: replace
  the sibling repo name (and any of its paths / env prefix) with "a sibling project" /
  "the sibling project's"; where a sentence only makes sense with the toolkit, add
  "(retired in the public-release privacy scrub)".
- `git grep -n -E 'nas-canonical|nas_canonical|nas-drift'` → only historical mentions in
  `plans/complete/` and `docs/archive/` may remain, none in live code, recipes or current docs.

### Step 6 — Mechanical scrub of absolute user paths
**Model:** sonnet — generic regexes, verified by the scanner.

Write a throwaway script **outside the repo** (session scratchpad; use the Write tool — the
Bash tool mangles `\\`) that rewrites tracked `*.md` files listed by
`git grep -l -i -E '[a-z]:.users.|c--users-'`, applying these Python regexes in order
(written here as Python raw strings):
1. `r"(?i)[a-z]:[\\/]users[\\/][^\\/\s'\"]+[\\/]dev[\\/]evertold[\\/]"` → `""` (path becomes repo-relative)
2. `r"(?i)[a-z]:[\\/]users[\\/][^\\/\s'\"]+(?=[\\/])"` → `"~"`
3. `r"(?i)c--users-[a-z0-9_.-]+?-dev-evertold"` → `"<project-memory-dir>"`
Read/write UTF-8, preserve line endings (`newline=""`). Do not commit the script. Then targeted
hand edits for what the regexes cannot know: in
`plans/complete/nas-testing-checkpoints/nas-testing-checkpoints-phase-02.md`, the LAN IP
default → `<nas-host>` and the NAS account default → `<nas-user>`; the non-standard SSH port
default wherever it appears in tracked text outside `.env.example` → `<ssh-port>` (`git grep -n -w`
on the old port value from the scripts' pre-change diff). Leave Synology `/volume1/...` paths
(generic). Leave the author's first name (human decision).

### Step 7 — Residual hits to zero; human gate
**Model:** sonnet — judgment per masked hit, bounded by the scanner.

1. `just privacy-scan`. For each hit (location + entry #, value masked): open that line, replace
   the value with a neutral description or GLOSSARY role noun (Journaler/Viewer/Steward for
   family names; `example.com`/`.test` for emails/hosts). If a hit is in a file that should not
   ship at all, ask the human before deleting. Repeat until `privacy-scan: 0 hits`.
2. Ask the human to add `EVERTOLD_NAS_HOST`, `EVERTOLD_NAS_USER` and `EVERTOLD_NAS_PORT` to their
   untracked `.env` (the agent must not read it), then run `just nas-env -DryRun` and confirm it
   targets their NAS.
3. Record for release phase 6: append to this feature's strategy a `## Dropped from HEAD`
   section listing `ops/nas-canonical/` and `backend/tests/test_nas_canonical_drift.py` (paths
   only), so phase 3 can copy it into the phase-6 notes.

## Tests
Files: `backend/tests/test_nas_checkpoint_script.py` (ops), `backend/tests/test_ops_deploy_scripts.py` (ops).

| Test | Setup | Expected |
|---|---|---|
| `test_missing_nas_host_fails_with_key_name` | `fake_env={"EVERTOLD_NAS_HOST": None}`, no `.env` in scratch repo, `-Action list` | exit ≠ 0; stderr contains `EVERTOLD_NAS_HOST`; ssh log empty |
| `test_missing_nas_user_fails_with_key_name` | same for `EVERTOLD_NAS_USER` | exit ≠ 0; stderr names `EVERTOLD_NAS_USER` |
| `test_nas_host_falls_back_to_dotenv` | env host removed; scratch `.env` has `EVERTOLD_NAS_HOST=from-dotenv.test`; `FAKE_SSH_ARGV_LOG` | argv contains `tester@from-dotenv.test` |
| `test_process_env_beats_dotenv` | env `from-env.test`, `.env` `from-dotenv.test` | argv contains `@from-env.test`, not the dotenv host |
| `test_port_defaults_to_22` | no port in env or `.env` | argv contains `-p 22` |
| `test_nas_scripts_have_no_literal_host_or_user_default` | text read of the 3 scripts | no `else {` / quoted literal on `$NasHost`/`$User` param lines |
| `test_deploy_scripts_parse[scripts/lib/NasConfig.ps1]` | parser | 0 parse errors |
| existing `test_nas_checkpoint_script.py`, `test_env_example.py`, `test_ops_deploy_scripts.py` | — | still green |

## Verification
- `just check-fast`
- `just test-api-ops` (touches `scripts/` and `ops/`).
- `just privacy-scan` → `privacy-scan: 0 hits`.
- `git grep -n -E 'nas-canonical|nas_canonical|nas-drift' -- ':!plans/complete' ':!docs/archive'` → no output.
- `git grep -l -i -E '[a-z]:.users.|c--users-'` → no output (or only lines that are not absolute user paths).
- Human: `just nas-env -DryRun` targets their NAS using values from `.env`.
