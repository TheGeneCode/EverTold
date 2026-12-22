# Plan: Harden the NAS updater against stale/old deploy branches and ssh stderr noise; make `stable` the default branch

## Context
On 2026-12-22 the scheduled updater spent its whole nightly window failing. The deploy clone had
sat on a test branch since August. That branch was later deleted upstream, but `git fetch origin`
never prunes, so its remote-tracking ref survived and the "origin has no '<branch>' branch" guard
passed. Each tick hard-reset the clone onto the four-month-old commit, which also replaced
`scripts/nas-update.sh` on disk with the August version (it defaulted to `main`). From then on
ticks alternated: the current updater followed the checkout to the August tree (aborting with a
misleading "EVERTOLD_INGRESS is not a known ingress" message, because that tree has no
`scripts/prod-compose-args.sh`), and the August updater reset back to `main` and built it with the
wrong compose files and a `curl` health probe the image does not ship. Separately,
`just nas-deploy` failed in its sudo preflight: OpenSSH 10.1+ prints a post-quantum key exchange
warning on stderr, and Windows PowerShell 5.1 turns redirected native stderr into a terminating
`NativeCommandError` under `$ErrorActionPreference = "Stop"`. The user gets an updater that
refuses a gone or pre-resolver branch loudly *before* touching the clone, and Windows helper
scripts that tolerate ssh chatter.

A product decision made in the same session (2026-12-22) also lands here: **`stable` is the
default branch for installs that build from git; `main` is opt-in.** The maintainer runs a
release on `main` for a while, then promotes it to `stable` by hand. Promotion is deliberately
**not** automated, since not every release becomes stable. Today the docs tell new installs to
clone and follow `main`, and treat `stable` as a branch a self-hoster creates and pushes
themselves. Step 5 rewrites them. It shares this plan because it rewrites the same `UPDATE.md`
section Step 4 touches, and because the updater's new abort hints name `stable`.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Updater under change | `scripts/nas-update.sh` (`abort_run`, `git fetch origin`, `origin has no '$DEPLOY_BRANCH' branch` guard, hard reset, `prod-compose-args.sh` resolve) |
| Compose resolver the guard checks for | `scripts/prod-compose-args.sh` |
| Shared PowerShell helpers (dot-sourced by all three scripts) | `scripts/lib/NasConfig.ps1` |
| Native ssh/scp call sites | `scripts/nas-deploy.ps1` (`Invoke-Nas`, `Assert-NasSudo`), `scripts/nas-checkpoint.ps1` (`Invoke-Nas`, `Invoke-NasCapture`, two `& scp`), `scripts/sync-env-to-nas.ps1` (`& scp`, `& ssh ... chmod 600`) |
| Functional updater harness (real git origin/clone, docker/curl/sleep stubbed via `$BASH_ENV`) | `backend/tests/test_nas_scripts_functional.py`: `bash_env_stubs`, `git_env`, `origin_and_clone`, `_push_new_commit`, `_nas_update_env`, `_run_nas_update`, `_assert_aborted_before_build`, `_self_located_update`, constants `NAS_UPDATE`, `PROD_COMPOSE_ARGS`, `DOTENV_LIB` |
| Fake ssh for nas-deploy.ps1 | `backend/tests/test_ops_deploy_scripts.py`: `_FAKE_SSH_PS1`, `fake_ssh_bin`, `_run_nas_deploy`, `pytestmark_nas_deploy` |
| Fake ssh/scp for nas-checkpoint.ps1 | `backend/tests/test_nas_checkpoint_script.py`: `_FAKE_SSH_PS1` |
| Docs | `docs/ops/UPDATE.md` § "If something goes wrong" (after "### An update seems stuck"), § "Automatic updates (optional)", § "Holding updates until you promote them (optional)" (being replaced); `README.md` and `docs/QUICKSTART.md` clone lines; `docs/ops/DEPLOY.md` clone block; `docs/DEVELOPMENT.md` § "Cutting a release"; `docs/ARCHITECTURE.md` § "Deployment & ops"; `CHANGELOG.md` `[Unreleased]` |
| Link checker | `scripts/check_links.py` (run by `just check-fast`; catches the renamed UPDATE.md anchor) |

## Approach
Two changes to the updater, both before anything is reset or built. First, `git fetch --prune
origin`, so a branch deleted upstream drops its tracking ref and the existing "origin has no
branch" abort fires. Second, a new check that runs *before* the hard reset: when the updater runs
from inside the deploy clone (the normal install), the reset rewrites its own `scripts/`
directory. So if `origin/<branch>` has no `scripts/prod-compose-args.sh`, the run aborts, leaving
the clone and its updater where they are. That one check covers every pre-resolver tree, including
today's `origin/stable`, which predates the resolver. The check is skipped when the updater runs
from outside the clone, which is the functional tests' layout, because then the reset cannot
replace it.

Rejected:
- **Wrapping the script body in `{ ...; exit; }` or re-exec'ing from a temp copy** to survive the
  file being rewritten mid-run. On the NAS, the logged failure lines (216, 110) are each version's
  own `compose up --build` line. git replaces files by unlink + create, so a running bash keeps
  reading the old inode. Nothing was corrupted mid-run; the hazard was the *next* tick running an
  older updater, and the pre-reset check closes that.
- **Refusing any deploy that is not a descendant of the stamped commit.** That would have caught
  this too, but it contradicts the documented hard-reset-on-force-push design (diverged history is
  alerted and reset, not refused). Not done.
- **Silencing the ssh warning with an ssh option.** `WarnWeakCrypto` exists only in OpenSSH 10.1+.
  Older clients, including the Windows built-in one, exit with "Bad configuration option", and
  `LogLevel=ERROR` would hide useful notices. Instead, one shared PowerShell helper runs ssh/scp
  with a scope-local `$ErrorActionPreference = "Continue"` and re-emits stderr lines as warnings.
  Callers already judge success by `$LASTEXITCODE`.

## Implementation Steps
**Model profile:** 0 opus · 5 sonnet · 0 haiku

### Step 1 — Updater: prune on fetch + pre-reset resolver check
**Model:** sonnet — two small, fully specified edits with functional tests behind them.

`scripts/nas-update.sh`:

1. Replace `git fetch origin 2>&1 | tee -a "$LOG_FILE"` with
   `git fetch --prune origin 2>&1 | tee -a "$LOG_FILE"` (keep the `log "git fetch origin..."` line,
   but change its text to `"git fetch --prune origin..."`). Add a comment above it:
   ```bash
   # --prune: a branch deleted upstream otherwise survives here as a remote-tracking ref forever,
   # and the "origin has no branch" check below passes against that ghost -- the deploy clone
   # then hard-resets onto whatever commit the deleted branch last pointed at (2026-12-22: a
   # months-old test branch, deployed every tick of a night).
   ```
   Note: `test_evertold_image_in_env_file_stops_the_run_before_any_build` asserts
   `"git fetch origin" not in` the log. Change that assertion to `"git fetch" not in`, so the test
   still proves the run stopped before fetching.

2. Extend the hint lines of the existing `abort_run "origin has no '$DEPLOY_BRANCH' branch to deploy"`
   call:
   ```bash
   abort_run "origin has no '$DEPLOY_BRANCH' branch to deploy" \
       "fix: git -C $REPO_DIR switch stable (the default; main follows every change) -- a branch deleted upstream lands here"
   ```

3. Immediately after that `if ! git rev-parse --verify ...; fi` block, and **before**
   `if ! git merge-base --is-ancestor ...`, add:
   ```bash
   # When this updater runs from the deploy clone (the normal install), the hard reset below
   # rewrites its own scripts/ directory, and the next tick runs whatever nas-update.sh that tree
   # holds. A tree from before the compose resolver carries an older updater with different
   # defaults: on 2026-12-22 alternate ticks deployed two different branches, each version undoing
   # the other. Checked against origin's tree *before* resetting, so the clone and the updater stay
   # put. Skipped when this script lives outside $REPO_DIR, where the reset cannot replace it.
   if [ "$(cd "$SCRIPT_DIR" && pwd -P)" = "$(pwd -P)/scripts" ] \
       && ! git cat-file -e "origin/$DEPLOY_BRANCH:scripts/prod-compose-args.sh" 2>/dev/null; then
       abort_run "origin/$DEPLOY_BRANCH predates scripts/prod-compose-args.sh, so this updater cannot deploy it" \
           "fix: git -C $REPO_DIR switch to a current branch (stable is the default, main follows every change) -- docs/ops/UPDATE.md"
   fi
   ```
   (`cd "$REPO_DIR"` has already run at this point, so `pwd -P` is the resolved clone.) `abort_run`
   writes the failed status, alerts, and exits 1. The EXIT trap releases the lock. Leave the
   post-reset `prod-compose-args.sh` abort message as it is: it still describes the only way left
   to reach it, which is an unknown `EVERTOLD_INGRESS`.

### Step 2 — Updater functional tests
**Model:** sonnet — extends a named harness with new cases; the main judgement is moving the existing self-located tests onto committed scripts.

`backend/tests/test_nas_scripts_functional.py`:

1. New helper, placed just above `_self_located_update`:
   ```python
   def _commit_updater_into_origin(
       origin: Path, tmp_path: Path, git_env: dict[str, str]
   ) -> None:
       """Commit the real updater, its compose resolver and its dotenv lib onto origin's main,
       so a clone of main holds them as tracked files -- the production layout, where the
       updater's hard reset rewrites its own scripts/ directory."""
   ```
   It clones origin `main` into `tmp_path / "staging-updater"`, sets `core.autocrlf false`, writes
   `scripts/nas-update.sh`, `scripts/prod-compose-args.sh` and `scripts/lib/dotenv.sh` with
   `write_bytes` from `NAS_UPDATE`, `PROD_COMPOSE_ARGS` and `DOTENV_LIB`, then runs
   `git add scripts`, `git commit -q -m "add updater"` and `git push -q origin HEAD:main`.

2. Change `_self_located_update` so it calls `_commit_updater_into_origin(origin, tmp_path,
   git_env)` *before* its `git clone`, and delete its four `write_bytes`/`mkdir` lines (the
   scripts now arrive with the clone). `copy` stays `repo / "scripts" / "nas-update.sh"`. Without
   this, the Step 1 check would abort both existing self-located tests, because origin's tree would
   have no resolver.

3. New helper `_committed_clone(tmp_path, git_env, origin) -> Path`. It calls
   `_commit_updater_into_origin`, clones origin `main` into `tmp_path / "home" / "repo"` with
   `core.autocrlf false`, and returns the clone. Tests that want the standard `tmp_path`
   status/log paths use it with
   `_nas_update_env(tmp_path, bash_env_stubs, git_env, clone)` and run
   `_run([BASH, posix_path(clone / "scripts" / "nas-update.sh")], env=env, timeout=60)`.

4. Add the tests in the Tests table below, in the "deploy-decision boundaries" section next to
   `test_missing_origin_branch_aborts_before_build`.

### Step 3 — PowerShell: one native-call helper, used by every ssh/scp call
**Model:** sonnet — fully specified helper plus a mechanical swap at 7 call sites, caught by the fake-ssh tests.

1. `scripts/lib/NasConfig.ps1`: append the following (it has to stay compatible with Windows
   PowerShell 5.1):
   ```powershell
   # Runs ssh/scp (or any native tool) without letting its stderr end the script. Windows
   # PowerShell 5.1 wraps each stderr line of a native command as an ErrorRecord whenever stderr
   # is redirected -- by `2>&1` / `2>$null`, or because whoever started powershell.exe (just,
   # pytest) redirected it -- and under the callers' `$ErrorActionPreference = "Stop"` the first
   # one is a terminating NativeCommandError. ssh writes routine notices there (OpenSSH 10.1+
   # warns about a non-post-quantum key exchange on every connection), so a healthy call died
   # before its exit code was read. Callers judge success by $LASTEXITCODE, which this preserves;
   # stderr lines are re-emitted as warnings, so `*> $null` still silences them.
   # Not an ssh -o option: WarnWeakCrypto is unknown to pre-10.1 clients (fatal "Bad
   # configuration option"), and LogLevel=ERROR would hide notices worth seeing.
   function Invoke-NasNative {
       param(
           [Parameter(Mandatory)][string]$FilePath,
           [string[]]$ArgumentList = @()
       )
       $ErrorActionPreference = "Continue"
       & $FilePath @ArgumentList 2>&1 | ForEach-Object {
           if ($_ -is [System.Management.Automation.ErrorRecord]) { Write-Warning $_.ToString() }
           else { $_ }
       }
   }
   ```

2. Replace every direct native ssh/scp invocation with the helper, keeping the arguments
   identical:
   - `scripts/nas-deploy.ps1` `Invoke-Nas`:
     `Invoke-NasNative ssh ($sshOpts + @("${User}@${NasHost}", $Cmd))`
   - `scripts/nas-deploy.ps1` `Assert-NasSudo`:
     `Invoke-NasNative ssh ($sshOpts + @("${User}@${NasHost}", "sudo -n $DockerBin version --format '{{.Server.Version}}'")) *> $null`
     (the `*>` replaces `> $null 2>&1`, so the re-emitted warnings are silenced too).
   - `scripts/nas-checkpoint.ps1` `Invoke-Nas` and `Invoke-NasCapture`: same shape. Keep the
     remote `"$Cmd 2>&1"` text in `Invoke-NasCapture` unchanged.
   - `scripts/nas-checkpoint.ps1`, both `& scp @scpOpts ...` lines:
     `Invoke-NasNative scp ($scpOpts + @((ConvertTo-ScpPath $localDb), (ConvertTo-ScpPath $localMeta), "${User}@${NasHost}:$RemoteCheckpoints/$Name/"))`,
     and the same shape for the pull line. Every `$local*` argument keeps its
     `ConvertTo-ScpPath` wrapper.
   - `scripts/sync-env-to-nas.ps1`: the `& scp @scpOpts $rootEnv $dest` line and the
     `& ssh @sshOpts ... "chmod 600 ..."` line.

   Every existing `$LASTEXITCODE` check after these calls stays as it is.

3. `backend/tests/test_ops_deploy_scripts.py`
   `test_nas_checkpoint_hands_scp_forward_slash_local_paths`: change the line filter from
   `startswith("& scp ")` to `startswith("Invoke-NasNative scp ")`. Keep the
   `ConvertTo-ScpPath {local_arg}` assertion. Also update the comment at about line 239 that says
   the fake intercepts "every `& ssh ...` call" so it reads "every ssh call".

### Step 4 — PowerShell tests + docs
**Model:** sonnet — test cases on existing fakes plus a docs section.

1. `backend/tests/test_ops_deploy_scripts.py` `_FAKE_SSH_PS1`: add as the first statement after
   `$cmdText = ...`:
   ```powershell
   # The OpenSSH 10.1+ post-quantum notice (and any other ssh chatter) arrives on stderr; a
   # caller that treats native stderr as fatal fails here before the exit code is read.
   if ($env:FAKE_SSH_STDERR) { [Console]::Error.WriteLine($env:FAKE_SSH_STDERR) }
   ```
   Add `("FAKE_SSH_STDERR", ssh_stderr)` to `_run_nas_deploy`'s env loop, with a new keyword
   parameter `ssh_stderr: str | None = None`.
2. `backend/tests/test_nas_checkpoint_script.py` `_FAKE_SSH_PS1`: add the same `FAKE_SSH_STDERR`
   line, plus the matching env plumbing in that file's run helper (read it first and follow its
   existing pattern).
3. Add the PowerShell tests from the Tests table.
4. `docs/ops/UPDATE.md`:
   - Under "## If something goes wrong", after "### An update seems stuck", add
     `### Updates stopped: the deploy branch is gone or too old`. It should say: the server follows
     whatever branch its clone has checked out. If `deploy-status.json` says
     `origin has no '<branch>' branch` (the branch was deleted upstream) or
     `predates scripts/prod-compose-args.sh` (the branch is older than this updater), nothing was
     reset or rebuilt and the stack still serves `deployed_commit`. Fix with
     `git -C "$EVERTOLD_HOME/repo" switch stable` (or `main`), then run `scripts/nas-update.sh` or
     wait for the next run. Keep it generic: no hostnames, usernames or maintainer-specific
     paths, and link to the Step 5 section "Which branch the server follows".

### Step 5 — Docs: `stable` is the default branch for git-built installs
**Model:** sonnet — prose edits across six docs, each location named; the link checker and docs-accuracy tests catch broken anchors.

Policy to state everywhere, consistently and generically (no maintainer-specific detail):
`stable` holds released versions the maintainer has run for a while before promoting. `main`
gets every merged change and is for people who want to test. Nothing promotes automatically.

1. `README.md` (the Quickstart `git clone` line, about line 67) and `docs/QUICKSTART.md` (section "1. Get
   the code", about line 16): change the clone to
   `git clone -b stable https://github.com/TheGeneCode/EverTold.git evertold && cd evertold`.
   In QUICKSTART, add one short sentence under it: `stable` is the tested release line, and
   `main` has the newest changes (see docs/ops/UPDATE.md, "Which branch the server follows").
2. `docs/ops/DEPLOY.md` (clone block, about lines 44-50): keep `git checkout v<version>` for the
   by-hand route (a pinned release). After the paragraph that explains `<version>`, add: if you
   will use the scheduled updater, run `git switch stable` instead. The updater follows a branch,
   and stops on a pinned tag (detached HEAD) on purpose.
3. `docs/ops/UPDATE.md`:
   - The route table, "Scheduled (optional)" row, line 19: replace "You want a push to `main` (or
     to a [branch you promote to](#holding-updates-until-you-promote-them-optional))" with "You want
     each promoted release (the `stable` branch, or every change on `main` if you
     [opt in](#which-branch-the-server-follows))".
   - "## Automatic updates (optional)" intro: replace "(`main` after a fresh clone)" with
     "(`stable` if you cloned as the install guide says)". Add a new step 1 before the current
     step 1, and renumber the rest: "Put the clone on the branch to follow:
     `git -C "$EVERTOLD_HOME/repo" switch stable`. A clone on a pinned tag (`git checkout v<version>`)
     makes every run stop, on purpose."
   - Replace the whole "### Holding updates until you promote them (optional)" section, keeping
     its closing rollback blockquote, with `### Which branch the server follows`, containing:
     a two-row table (`stable`: the default, released versions promoted after testing, moves
     only when the project promotes a release; `main`: every merged change, for testers, may
     break); how to switch (`git -C "$EVERTOLD_HOME/repo" fetch origin && git -C "$EVERTOLD_HOME/repo" switch <branch>`;
     every route follows the checkout, and Windows helper users set `EVERTOLD_NAS_BRANCH` so the
     "HEAD differs" warning compares against the right branch); and a labelled breakout
     `> **Running your own fork:**` that condenses the old steps (create `stable` in your fork,
     promote with `git push origin main:stable`, which refuses a non-fast-forward).
     Update the rollback blockquote's "Do not force-push `stable`" wording to say promotion only
     ever moves forward.
4. `docs/DEVELOPMENT.md`, "## Cutting a release": add step 7, "Promote to `stable` when the
   release has proven itself on `main` (there is no fixed soak time, and not every release gets
   promoted): `git push origin v<version>^{commit}:refs/heads/stable`. Git refuses this unless it
   is a fast-forward, which is what you want. Never move `stable` backwards: installs that follow
   it would rebuild older code against a database already migrated forward." Also add one
   sentence to step 4: the `latest` image tag moves on every non-pre-release tag regardless of
   `stable`, so image installs should pin `<version>` (the docs already tell them to).
5. `docs/ARCHITECTURE.md`, "## Deployment & ops": add one bullet,
   `**Deploy branch.** Installs that build from git follow \`stable\` (released versions,
   promoted by hand after running on \`main\`), and \`main\` is opt-in. The scheduled updater
   follows whatever branch the clone has checked out, refuses a branch that no longer exists
   upstream or whose tree predates \`scripts/prod-compose-args.sh\`, and stops on a detached
   HEAD.`
6. `CHANGELOG.md` `## [Unreleased]`: add a `### Changed` subsection with one entry: new installs
   now clone and follow the `stable` branch (tested releases) instead of `main`. Add a `### Fixed`
   subsection with two entries: the scheduled updater no longer deploys a branch that was deleted
   upstream, or one older than itself; and the Windows helper scripts no longer fail when ssh
   prints a warning.

`.env.example`'s `EVERTOLD_NAS_BRANCH=main` default stays as it is. It only sets what the Windows
helpers' "HEAD differs" warning compares against, and those helpers are for people developing
on a PC, who work on `main`.

## Tests
Fixtures: `bash_env_stubs`, `git_env` and `origin_and_clone` in
`backend/tests/test_nas_scripts_functional.py`, and `fake_ssh_bin` with `_run_nas_deploy` in
`backend/tests/test_ops_deploy_scripts.py`.

| Test name | Setup | Expected |
|---|---|---|
| `test_branch_deleted_upstream_aborts_before_reset` (functional) | `origin_and_clone`. Push `refs/heads/gone` to origin from the clone, then `git switch -q -c gone origin/gone` in the clone after a fetch. Push a new commit to origin main. Delete `gone` on origin (`git -C <origin> branch -D gone`, or `git push origin --delete gone` from a staging clone). `DEPLOY_ALERT_URL` set. | `_assert_aborted_before_build(..., "origin has no 'gone' branch to deploy")`: exit 1, HEAD unchanged, no compose call, lock released, alert sent. This is the incident's regression test; without `--prune` it deploys the stale ref. |
| `test_pre_resolver_branch_aborts_before_reset_when_updater_lives_in_clone` (functional) | `origin_and_clone` (seed commit has only `a.txt`). Push `refs/heads/old` at the seed commit. Then `clone = _committed_clone(...)` (main now holds `scripts/`). `env = _nas_update_env(tmp_path, ..., clone, DEPLOY_BRANCH="old", DEPLOY_ALERT_URL=...)`, run the clone's own `scripts/nas-update.sh`. | `_assert_aborted_before_build(tmp_path, clone, ..., "predates scripts/prod-compose-args.sh")`. `clone / "scripts" / "nas-update.sh"` still exists, and `clone / "a.txt"` content is unchanged. |
| `test_updater_in_clone_deploys_when_target_has_resolver` (functional) | `clone = _committed_clone(...)`, then `_push_new_commit(origin, ...)` (the `_push_new_commit` clone of main carries `scripts/` forward). Run the clone's own updater with `DEPLOY_BRANCH` unset. | Exit 0, status `ok`, `target_commit` equals the new sha, and the stamp is written. Proves the check passes for a current tree in the production layout. |
| `test_nas_update_defaults_follow_the_script_location` / `test_nas_update_env_overrides_still_win` (existing, refactored helper) | `_self_located_update` now commits the scripts into origin. | Unchanged expectations still pass. |
| `test_nas_deploy_survives_ssh_stderr_warnings` (ops deploy) | `_run_nas_deploy(["-SkipEnv"], ..., status_json=<ok status JSON as in test_nas_deploy_status_ok_reports_target_commit>, ssh_stderr="** WARNING: connection is not using a post-quantum key exchange algorithm.")` | `returncode == 0`, the success line that `test_nas_deploy_status_ok_reports_target_commit` asserts appears in stdout, and `NativeCommandError` is not in stderr. Fails before Step 3 at `Assert-NasSudo`. |
| `test_nas_deploy_sudo_refusal_still_detected_with_ssh_stderr` (ops deploy) | Same as `test_nas_deploy_aborts_before_deploying_when_sudo_is_not_permitted`, plus `ssh_stderr=...`. | Still exits non-zero with the sudoers guidance, and no `nas-update.sh` call is in the ssh log. The helper must not hide a real nonzero exit. |
| `test_nas_checkpoint_survives_ssh_stderr_warnings` (checkpoint) | The simplest existing successful checkpoint invocation in that file (e.g. `-Action list`), plus `FAKE_SSH_STDERR` set. | Same result as without the warning: exit 0 and the expected output. |
| `test_nas_scripts_call_ssh_and_scp_only_through_the_helper` (static, ops deploy) | Read `scripts/nas-deploy.ps1`, `scripts/nas-checkpoint.ps1` and `scripts/sync-env-to-nas.ps1`. | No non-comment line matches `^\s*(\$\w+\s*=\s*)?&\s*(ssh|scp)\b`, and `function Invoke-NasNative` is in `scripts/lib/NasConfig.ps1`. Guards against a new raw call reintroducing the bug. |

## Verification
- `just check-fast`
- `just test-api-ops`. Required because this touches `scripts/`. It runs
  `test_nas_scripts_functional.py`, `test_ops_deploy_scripts.py`, `test_nas_checkpoint_script.py`
  and `test_ops_docs_accuracy.py`.
- After the change, `grep -rn "holding-updates-until-you-promote-them" --include=*.md .` (excluding
  `plans/complete/` and `docs/archive/`) returns nothing.
- **Human, not part of the run:** once these docs are on `main`, they send new installs to
  `stable`, which still points at v1.0.0. That tree predates the resolver, so the new check makes
  the scheduled updater refuse it. When v1.1.0 or later has proven itself, promote it with
  `git push origin v1.1.0^{commit}:refs/heads/stable`. The maintainer decided on 2026-12-22 not
  to push this as part of the plan.
- Smoke, by the human, after merge and push to `main`. These are intents, not commands this plan
  adds:
  - From the dev box, `just nas-deploy -SkipEnv` completes and prints the deployed commit, even
    though ssh prints the post-quantum warning.
  - On the server, `bash "$EVERTOLD_HOME/repo/scripts/nas-update.sh"` logs
    `git fetch --prune origin...` and finishes no-op or deployed. Then
    `DEPLOY_BRANCH=stable bash .../nas-update.sh` (while `origin/stable` still predates the
    resolver) aborts with `predates scripts/prod-compose-args.sh`, and HEAD is unchanged
    (`git -C .../repo rev-parse HEAD` is the same before and after).
