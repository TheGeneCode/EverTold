# Plan: Checkpoints and updates, written for any reader

## Phase Context
Phase 2 of 4 (index: `plans/publish-ready-docs/strategy-publish-ready-docs.md`). Phase 1
removed every pointer to the private tracking docs and added
`test_no_public_file_names_a_private_tracking_doc`. This phase does three things:
- Rewrites `docs/ops/CHECKPOINTS.md` so its remote half works on any ssh-reachable Docker
  host.
- Restructures `docs/ops/UPDATE.md` into a short main path plus labelled sections.
- Removes the "maintainer's setup" voice from every runbook, and adds a guard against it.

Run after `publish-ready-docs-phase-01.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes
from its checkpoint.

## Context
The public docs should help any potential Steward with plain, generally applicable language,
not describe one maintainer's machines. CHECKPOINTS.md says "the NAS" and "this machine", and
its remote half works only through a Windows PowerShell helper (`scripts/nas-checkpoint.ps1`).
The plain ssh commands are buried in a "no-`just` fallback". UPDATE.md's "By hand" list
runs to 13 steps: the routine update is steps 1–6, and the rest is rollback, lock
directories, image bumps and disk cleanup. Four runbooks still frame breakouts as "the
maintainer's" setup.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Checkpoint restore sequence (stop → throwaway `run --rm --entrypoint ''` restore → start → poll health) | `scripts/nas-checkpoint.ps1` `restore` branch (lines ~221–270) |
| Checkpoint copy (scp `db.sqlite` + `meta.json`, then read back) | `scripts/nas-checkpoint.ps1` `push`/`pull` branches |
| Checkpoint CLI subcommands/flags | `python -m evertold.checkpoint --help` (`backend/src/evertold/checkpoint/`) |
| Runbook header rule (Who/You need/Time within 15 lines of the title) | `backend/tests/test_ops_docs_accuracy.py::test_every_runbook_opens_with_who_needs_time` |
| Synology tokens only under a heading matching `synology` or `helper scripts` | `backend/tests/test_ops_docs_accuracy.py::synology_offenders` / `_SYNOLOGY_HEADING` |
| Every `just` recipe, repo path, script flag and env var named in docs must exist | `backend/tests/test_ops_docs_accuracy.py` (`test_every_*_named_in_docs_*`) |
| Relative links and `#anchors` resolve | `scripts/check_links.py` via `backend/tests/test_check_links.py` (in `check-fast`) |
| UPDATE.md must carry the whole sudoers grant body verbatim | `backend/tests/test_ops_deploy_scripts.py` (~line 592, `ops`-marked) |
| Section-aware guard pattern | `backend/tests/test_ops_docs_accuracy.py` `headings_at`, `synology_offenders`, `RUNBOOKS`, `_rel` |

## Approach
**Writing rules for every doc this strategy touches** (phases 2–4 repeat them):
1. The main path is numbered, plain and short. A step is one action plus what you should
   see. "Why" goes in at most one sentence.
2. Anything that only some readers need (a platform, a failure, an alternative route, an
   internal detail) goes in a labelled breakout. Use either a `### If …` / `## On a …`
   section after the main path, or a blockquote opening with a bold label
   (`> **If your account cannot reach Docker:** …`). The heading says who it is for.
3. Contributor-only material (checklists for changing `ops/` or scripts) leaves the
   runbook. Phases 3–4 move it to `docs/ops/OPS-CHECKS.md`.
4. No "the maintainer", "my", "this machine (meaning one specific box)", "the NAS (meaning
   one specific box)", incident dates, or one-off backup-file names. Say "your server"; say
   "a Synology NAS" only inside a Synology section.
5. Keep every command, flag, env var and path accurate. The accuracy guards check them.
   Keep the `**Who this is for:**` / `**You need:**` / `**Time:**` header.

CHECKPOINTS becomes local workflow → generic ssh-host workflow → an optional
"helper scripts" breakout for the Windows shortcut. UPDATE keeps steps 1–6 **with the same
numbers** (`plans/publish-evertold-rewrite-history.md` Gates 1 and 8 cite "§ By hand steps 1,
4–6"). Everything after step 6 moves into named sections.

Rejected: labelling CHECKPOINTS' remote half "maintainer-only" and leaving it. Anyone running
a test server benefits, and the generic commands already exist inside the helper.

## Implementation Steps
**Model profile:** 0 opus · 5 sonnet · 0 haiku

### Step 1 — Rewrite `docs/ops/CHECKPOINTS.md`
**Model:** sonnet — content fully specified; reuse existing paragraphs where noted
Target outline (replace the whole file):

```
# Test-state checkpoints
**Who this is for:** testers and developers. Not needed to run Evertold for a family.
**You need:** a dev checkout, or shell access to a test server running the production stack.
**Time:** seconds per checkpoint.

<2 sentences: a checkpoint is a named snapshot of a whole test instance (every table, so
sessions survive); it is NOT a backup — link BACKUPS.md; checkpoints are excluded from it.>

## 1. On your dev machine
  current §2 steps 1–7 verbatim
  > **Getting back in after a restore:** current "Never `just demo`" paragraph, trimmed to 3 lines
  > **Keeping a changed fixture:** current "--overwrite" line

## 2. On a test server
  One line: works on any Linux server you can reach with ssh that runs the production
  stack (DEPLOY.md). Run everything from `$EVERTOLD_HOME/repo`.
  ```bash
  cd "$EVERTOLD_HOME/repo"
  dc() { docker compose -f docker-compose.yml -f docker-compose.prod.yml "$@"; }
  ```
  > **If your account cannot reach Docker:** put `sudo` before `docker` in `dc`
  > (DEPLOY.md § Troubleshooting, permission denied row).
  1. Mark it disposable, once:
     `dc exec -T -u evertold app python -m evertold.checkpoint enable`
     **Bold warning:** never on an instance with a real family's data; undo with `… checkpoint disable`.
  2. Save: `dc exec -T -u evertold app python -m evertold.checkpoint save baseline --note "before testers start"`
     List: `… checkpoint list`
  3. Restore (tell testers first — see the breakout below):
     ```bash
     dc stop app
     dc run --rm --entrypoint '' app python -m evertold.checkpoint restore baseline --force
     dc start app
     curl -fsS https://<your-hostname>/api/health    # retry for up to 2 minutes: migrations run first
     ```
  4. Copy a checkpoint between machines: copy both files of
     `data/checkpoints/<name>/` (`db.sqlite`, `meta.json`) with `scp`, into the same path
     on the other side (`backend/data/checkpoints/<name>/` on a dev checkout), then run
     `… checkpoint show <name>` there to confirm it reads.
  > **Why `-u evertold`, and why restore runs without it:** current §3 parenthetical (uid 10001,
  > root-owned files) + the ps1 comment: restore runs in a throwaway container as root because
  > `/data` may hold root-owned files; the app's next start re-chowns them; `--force` is right
  > there because the open-database probe means nothing in a throwaway container.
  > **What a restore costs testers:** current "What a NAS restore costs" paragraph, "NAS" → "server".
  > **"No module named evertold.checkpoint":** the server runs an image older than the
  > checkpoint tool; update it (UPDATE.md).
  One line: all of this is ssh to the server; the Cloudflare Tunnel is not involved.

### Shortcut from a Windows dev box (optional helper scripts)
  2 sentences: `scripts/nas-checkpoint.ps1` wraps section 2 in one command each, using the
  same ssh settings as the deploy helper (UPDATE.md § helper scripts, `EVERTOLD_NAS_*` in
  CONFIGURATION.md). Despite the name it works with any ssh-reachable Linux server.
  the current "alpha/beta loop" code block, then the current `ckpt-nas-*` recipe table
  (from §9), then the health-wait sentence (EVERTOLD_NAS_HEALTH_ATTEMPTS / _DELAY), then
  the one-time `powershell -File scripts/nas-checkpoint.ps1 -Action enable -Force` line.

## 3. Safety
  current §5 verbatim

## 4. Things to know
  ### Schema drift      — current §6; fix "UPDATE.md §8" → "[UPDATE.md § Rolling back](UPDATE.md#rolling-back)"
  ### Where the files live — current §7; "on the NAS host" → "on a server"
  ### Known properties  — current §8

## 5. Command reference
  current local recipe table + the `--help` line. The NAS table moved into the shortcut section.
```
Drop: current §4 "Why sessions survive" as its own section. Fold one sentence into the intro.
Drop "Doing it without the tunnel" (replaced by the one-liner). Drop "**Deploy first.**"
(replaced by the "No module" breakout). Check every anchor that pointed into the old
section numbers: `git grep -n 'CHECKPOINTS.md' -- docs backend/tests justfile scripts`.
Only §-number prose refs need fixing; `backend/tests/test_ops_compose.py:841` says
"`docs/ops/CHECKPOINTS.md` §6", which becomes "§ Schema drift".

### Step 2 — Restructure `docs/ops/UPDATE.md`
**Model:** sonnet — moves existing text into named sections; content unchanged except where stated
- Delete the "First deploy after the non-root change" blockquote. Every public install
  starts after that change.
- **The ways an update happens** table: third row label → "From a Windows PC, one command
  (optional)", link → the renamed helper-scripts heading, description → "Helper scripts for
  managing your server from a Windows PC. Not needed to run Evertold."
- **By hand**: keep steps 1–6 with the same numbers. Three edits:
  - Step 3 keeps only the update command and "Migrations run automatically inside the
    container and are gated." Its `just check-ops` text moves to Occasional maintenance.
  - Step 5 → "shows `"journal_mode":"wal"`." The `alembic heads` comparison needs `uv` on
    the server, which a Steward's server lacks. Move that comparison into a breakout:
    `> **Checking the schema revision (needs a dev checkout):** …`.
  - After step 6: "That's it. The sections below are for when something goes wrong, or
    for occasional maintenance."
- New `## If something goes wrong`, with old steps 7, 8, 10, 11 and 12 as `###` subsections,
  in this order, text unchanged:
  - `### The container will not start` (the table)
  - `### Rolling back`
  - `### Did the last automatic update work?`
  - `### Forcing a rebuild`
  - `### An update seems stuck`
- New `## Occasional maintenance`, with old steps 9 and 13 plus step 3's `check-ops` text:
  - `### Bumping the pinned images`
  - `### Disk cleanup`
  - `### A full ops check on your server`
  The last one is step 3's `just check-ops` sentences, trimmed to: what it does, that it
  needs `just` and Docker on the server, and that you should run it once after a release
  changes `docker-compose.prod.yml`.
- `## Automatic updates (optional)` and its `### Synology DSM`: unchanged.
- Rename `## Optional: push-to-NAS helper scripts` → `## Optional: helper scripts for a
  Windows PC`. Opening paragraph →
  > Not needed to run Evertold. If you manage your server from a Windows PC, these
  > scripts copy `.env`, deploy and tail logs with one command each. They need
  > PowerShell, ssh and the `EVERTOLD_NAS_*` settings
  > (`[docs/CONFIGURATION.md](../CONFIGURATION.md)`). The names say NAS, but they work
  > with any Linux server you can reach with ssh. Checkpoint recipes (`ckpt-nas-*`) are in
  > `[CHECKPOINTS.md](CHECKPOINTS.md)`.

  In its steps, "on the NAS" → "on the server", and "One-time setup, on the NAS:" →
  "One-time setup:". Leave the sudoers block **byte-identical** (an ops test compares it
  with `scripts/nas-deploy.ps1`). In step 4, the DSM explanation sentence becomes
  "On a Synology NAS, DSM's …". The heading still matches the guard's `helper scripts`.
- Update every inbound link to the old anchor `#optional-push-to-nas-helper-scripts` →
  `#optional-helper-scripts-for-a-windows-pc`: `docs/DEVELOPMENT.md:88`,
  `docs/ops/DEPLOY.md:283,292`, the table row inside UPDATE.md. In `scripts/nas-deploy.ps1:171`
  the help text names a stale section "Push-button from the dev box". Change it to
  "Optional: helper scripts for a Windows PC". Check the `nas-deploy.ps1:12` and `:106`
  mentions still read correctly.

### Step 3 — Drop the maintainer voice from the other runbooks
**Model:** sonnet — line-level wording; phases 3–4 restructure these files further
- `docs/ops/DEPLOY.md:275-277`: heading `## Example: Synology DSM` → `## On a Synology NAS`;
  "The maintainer runs this on a Synology NAS. Everything above applies; these are the
  differences." → "Everything above applies on a Synology NAS. These are the differences."
  Fix the in-page link at line 88 (`#example-synology-dsm` → `#on-a-synology-nas`).
- `docs/ops/DEPLOY.md` § Synology troubleshooting, live-restore row: keep symptom, cause
  and fix. Delete "Seen 2026-10-06:", the Docker version aside and the
  "(backup of the bad config: `dockerd.json.bak-liverestore-…`)" clause. Rewrite as: "If
  `"live-restore": true` is set in `/var/packages/ContainerManager/etc/dockerd.json`, a
  dockerd restart can leave containers running without their DNS records …".
- `docs/ops/BACKUPS.md:131-133`: `### Example: a Windows PC` → `### If the backup machine is
  a Windows PC`; "The same route A, as the maintainer set it up on a Windows desktop." →
  "Route A, step by step, for a Windows PC."
- `docs/ops/BACKUPS.md:341-344`: `## Example: Synology DSM` → `## On a Synology NAS`; "How
  the maintainer's family instance lays this out on a Synology NAS (DSM). Nothing here is
  required elsewhere; substitute your own paths." → "One way to lay this out on a Synology
  NAS. Substitute your own paths."
- `docs/ops/RESTORE-DRILL.md:150`: `## 7. Drill log (the maintainer's Synology instance)` →
  `## 7. Tested runs`; "Your own drills go in your own copy of this table." → "Keep your
  own drill dates somewhere you will find them (a note beside your backup password works)."
  Phase 4 restructures this section further.
- `docs/DEVELOPMENT.md:30`: "and, for the maintainer only, scans against an untracked
  `.publish-denylist`" → "and, when an untracked `.publish-denylist` exists, scans against
  it".
- Fix any same-page or inbound anchor these renames break (`check_links` names them).

### Step 4 — Guard: runbooks are written for any reader
**Model:** sonnet — pure helper + one test beside the Synology guard
`backend/tests/test_ops_docs_accuracy.py`, after `test_synology_specifics_live_only_in_labelled_sections`:
```python
# Runbooks are for any Steward: no first-person maintainer setup in public instructions.
_MAINTAINER_VOICE = re.compile(r"\bthe maintainer\b|\bmaintainer's\b", re.I)
VOICE_DOCS: list[Path] = [*RUNBOOKS, REPO_ROOT / "docs" / "CONFIGURATION.md"]


def maintainer_voice_offenders(rel: str, markdown: str) -> list[str]:
    """`rel:line: text` for each line that frames instructions as the maintainer's own setup."""
    return [
        f"{rel}:{number}: {line.strip()[:80]}"
        for number, line in enumerate(markdown.splitlines(), start=1)
        if _MAINTAINER_VOICE.search(line)
    ]


def test_runbooks_are_written_for_any_reader() -> None:
    offenders = [
        o for doc in VOICE_DOCS for o in maintainer_voice_offenders(_rel(doc), doc.read_text(encoding="utf-8"))
    ]
    assert offenders == []
```
If `RUNBOOKS` gains `docs/ops/OPS-CHECKS.md` in phase 3, the guard covers it automatically.
Run the file. If CONFIGURATION.md has a hit, reword it ("the maintainer's" →
"optional").

### Step 5 — Close the local tracker entry (gitignored, local only)
**Model:** sonnet — file move of one section
In `docs/BACKLOG.md`, move the open section about CHECKPOINTS.md being written for one NAS
to the top of `docs/archive/BACKLOG-2026.md`. Add a closing line: "Closed <today>: remote
half rewritten for any ssh-reachable Docker host; Windows helper kept as a labelled
breakout." Never quote either file publicly.

## Tests
`backend/tests/test_ops_docs_accuracy.py` (pure cells, no fixtures):

| Test | Setup | Expected |
|---|---|---|
| `test_maintainer_voice_flags_phrase` (parametrize `"The maintainer runs this"`, `"the maintainer's setup"`, `"THE MAINTAINER"`) | `maintainer_voice_offenders("d.md", f"ok\n{s}\n")` | one offender, starting `d.md:2:` |
| `test_maintainer_voice_ignores_other_words` | `"maintainers of forks"`, `"maintenance window"` | `[]` |
| `test_runbooks_are_written_for_any_reader` | real docs | `[]` |

Existing tests that must stay green (they encode this phase's invariants):
- `test_every_runbook_opens_with_who_needs_time`
- `test_synology_specifics_live_only_in_labelled_sections`
- `test_every_just_recipe_named_in_docs_exists`, `test_every_repo_path_named_in_docs_exists`,
  `test_every_script_flag_named_in_docs_exists`, `test_every_env_var_named_in_docs_is_known`
- `backend/tests/test_check_links.py`
- The UPDATE.md sudoers-block test in `backend/tests/test_ops_deploy_scripts.py`

## Verification
- `just check-fast` — lint + unit tests, both stacks (doc guards, link and anchor check).
- `just test-api-ops` — required: `scripts/nas-deploy.ps1` changes, and the sudoers-block
  test that reads UPDATE.md is `ops`-marked.
- `just privacy-scan` → `0 hits`.
- `git grep -niE "the maintainer|maintainer's" -- docs/QUICKSTART.md docs/ops docs/CONFIGURATION.md`
  prints nothing.
- Read `docs/ops/CHECKPOINTS.md` § 2 and `docs/ops/UPDATE.md` § By hand as a newcomer would.
  Each runs top to bottom without opening a breakout. Compare the restore sequence with
  `scripts/nas-checkpoint.ps1`'s `restore` branch: same commands, same order.
