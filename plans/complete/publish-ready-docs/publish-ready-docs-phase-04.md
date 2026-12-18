# Plan: Plain backups and restore drill

## Phase Context
Phase 4 of 4 (index: `plans/publish-ready-docs/strategy-publish-ready-docs.md`).
- Phase 1 removed private-doc pointers.
- Phase 2 rewrote CHECKPOINTS.md and UPDATE.md, set the writing rules (phase 2 plan,
  § Approach, rules 1–5), and added the maintainer-voice guard.
- Phase 3 trimmed DEPLOY.md and created `docs/ops/OPS-CHECKS.md` for contributor checks.

This phase restructures `docs/ops/BACKUPS.md` and `docs/ops/RESTORE-DRILL.md` the same
way, and moves their contributor checklists into OPS-CHECKS.md.

Run after `publish-ready-docs-phase-03.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes
from its checkpoint.

## Context
BACKUPS.md is the page that decides whether a family's memories survive, and it opens on
internals: `unsubscribe_secret`, `link_secret` and blob sharding, before the reader has set
anything up. Its route B (a cloud bucket) is split from its own setup (§6, "The B2 swap").
The Windows route-A example repeats the append-only paragraph. A contributor checklist
("Verifying the engines") sits in the middle of reference material. A "migrating from
`--no-auth`" section covers only a pre-release setup. RESTORE-DRILL.md mixes the Steward's
quarterly drill with:
- a contributor checklist (§6);
- developer rules ("fix the restore path, never the assertion");
- a single instance's drill log, with Docker Desktop debugging notes.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Writing rules 1–5 | `plans/publish-ready-docs/publish-ready-docs-phase-02.md` § Approach |
| Contributor-checks home | `docs/ops/OPS-CHECKS.md` (phase 3) |
| Tested-runs table shape | `docs/QUICKSTART.md` § Tested runs |
| App copy that links the drill doc (keep the file name) | `frontend/src/lib/strings.ts:238` |
| Status-file contract cited elsewhere | `plans/publish-evertold-rewrite-history.md` cites "BACKUPS.md § 7 Reading the status files" (Gate 1 and its reference table) |
| Attachment-exclude guard | `backend/tests/test_ops_attachment_backup.py` (the "attachments IS backed up" bullet names it) |
| Guards | `backend/tests/test_ops_docs_accuracy.py` (header, Synology, accuracy, voice), `backend/tests/test_check_links.py`, `backend/tests/test_docs_structure.py` |

## Approach
BACKUPS becomes a setup page:
1. What protects your memories.
2. Set up the off-site copy: route A, then route B with its own setup, then the password.
3. Check it is working.
4. The same-building risk.

Reference material (retention, cost, status files, what is not backed up, files outside the
database) follows under a `## Reference` divider. The Windows and Synology notes are
labelled breakouts.

RESTORE-DRILL becomes: run it → read the result → every quarter → restoring for real → what
a passing drill looks like (sample output + tested runs). Restore-only detail moves out of
BACKUPS into § Restoring for real, as breakouts, because it matters at restore time, not at
setup. Both contributor checklists move to OPS-CHECKS.md.

**Kept section number:** BACKUPS "Reading the status files" stays findable by that title.
Its number changes, so Step 4 updates the publish plan's two citations to name the section
by title.

Rejected: dropping the status-file schema. The Steward screen, the restore drill and a
future monitor read it, and it is the one machine contract on the page.

## Implementation Steps
**Model profile:** 0 opus · 4 sonnet · 0 haiku

### Step 1 — Restructure `docs/ops/BACKUPS.md`
**Model:** sonnet — existing text moved; new text only where given
New layout:
```
# Backing up Evertold
header unchanged
Intro, 4 short lines:
  - Your family's memories live in `$EVERTOLD_HOME/repo/data/` (the database and the
    `attachments` folder). Until this page is done once, that is the only copy.
  - This page sets up two automatic copies; [the restore drill](RESTORE-DRILL.md) then
    proves they restore.
  - The "not to be confused with checkpoints" line, cut to one sentence.

## 1. What protects your memories
  the 3-layer table (unchanged) + the "Litestream is the fast-recovery layer …" paragraph
  + ONE new sentence: "Litestream copies the database only; photos and recordings are in
  the restic copy. [Restoring for real](RESTORE-DRILL.md#5-restoring-for-real-not-a-drill)
  covers what that means on the day."

## 2. Set up the off-site copy (once)
  route choice list (old §3 intro): route B links to `#route-b-a-cloud-bucket`
  ### Route A: rest-server on another machine      — old steps 1–6 unchanged
  ### If the backup machine is a Windows PC          — old Windows example; replace its
      duplicated append-only/residual-risk sentences in step 4 with "Append-only mode is not
      used — see step 4 above." Keep the Task Scheduler and firewall steps.
  ### Route B: a cloud bucket                        — old §6 text (B2 values, key env vars,
      "starts a new empty repository" warning), reworded only as the setup it now is
      ("switching" → "using"); the migration caution becomes a breakout
      `> **Moving from route A later:** …`.
  ### The repository password and RESTIC_REPOSITORY (both routes) — unchanged; append the
      "first run calls `restic init` automatically" sentence from the deleted migration section.

## 3. Check it is working
  - `/admin/backups` on the Steward screen shows both copies green (1–2 sentences).
  - To force a first off-site copy instead of waiting for 03:15: the old "bring the full
    stack up and force a restic run" code block, verbatim.
  - `GET /api/admin/attachments/integrity` reports `missing_count: 0`.

## 4. The same-building risk
  old §2 text, unchanged (its links to "section 6" → `#route-b-a-cloud-bucket`).

## Reference
  ### Retention policy           — old §4
  ### Cost                       — old §5 table
  ### Reading the status files   — old §7, unchanged
  ### What is not backed up      — old §8
  ### How attachments are stored — old "Attachments" section, including the memory watch item

## On a Synology NAS              — as phase 2 left it
```
Delete:
- the old intro paragraphs about `unsubscribe_secret`, `link_secret` and "What each layer
  actually copies" (they move in Step 2);
- "Migrating an existing rest-server" (pre-release only; its `restic init` sentence moves
  up);
- "Verifying the engines" (moves in Step 3).

Fix every in-page anchor these moves break (`check_links` names them). Old links to "section
6"/"§2" inside RESTORE-DRILL.md become title anchors.

### Step 2 — Restructure `docs/ops/RESTORE-DRILL.md`
**Model:** sonnet — existing text moved; new text only where given
```
# The restore drill
header unchanged
## 1. Why this exists        — first two sentences of old §1 only
## 2. Running it
  the two `just drill` commands, minus the "phase-12 acceptance bar" comment
  + "The drill works on a scratch copy in its own containers and never touches your data."
  + "Each takes a few minutes."
  > **What the drill does, step by step:** old §2 "Each run: seeds…" paragraph + isolation
  >   paragraph, merged and trimmed
  > **Investigating a failure:** the `--keep` paragraph
## 3. Reading the result
  "The last line is `DRILL PASS` or `DRILL FAIL`. On a pass, you are done."
  ### If it says DRILL FAIL — the old check table + the missing_count line + the row-count paragraph
## 4. Every quarter
  old §4. Changes:
  - step 1 → "Write down the date and the last line."
  - step 2 → "**If it failed, stop and fix it before anything else.** Never edit the drill
    to make it pass; [open an issue](https://github.com/TheGeneCode/EverTold/issues) if you
    cannot tell why it failed." The manifest-exclusion rule moves to OPS-CHECKS.
  - step 3 (cold copy): unchanged, links fixed to the BACKUPS title anchor.
  - The calendar-reminder paragraph: unchanged.
## 5. Restoring for real (not a drill)
  old steps 1–7 unchanged, then the raw-command paragraph, then breakouts moved from BACKUPS:
  > **Restoring from Litestream alone:** the old "What each layer actually copies"
  >   paragraph — photos and recordings come back listed but missing; restore
  >   `data/attachments/` from restic and check `/api/admin/attachments/integrity?deep=1`.
  > **Files outside the database:** the old `unsubscribe_secret` + `link_secret`
  >   paragraphs, merged into one: restic carries them, Litestream does not; what breaks
  >   if they are lost and how the app heals.
## 6. What a passing drill looks like
  the old "Acceptance artifact" check table (code block), introduced as "A green restic drill
  prints:"
  ### Tested runs
  | Date | Host | Source | Result |
  | 2026-08-07 | Docker Desktop (Windows 11, WSL2) | restic | DRILL PASS |
  | 2026-08-07 | Docker Desktop (Windows 11, WSL2) | litestream | DRILL PASS |
  > **Docker Desktop on Windows:** one sentence: the script keeps `/data` on a named volume
  >   because SQLite's WAL shared memory is unreliable on Windows bind mounts; nothing to do.
```
Delete old §6 (moves in Step 3), the Docker Desktop debugging paragraph, the
`demo_seed --force` note, and the hand-corruption narrative (Step 3 keeps the proof).
`frontend/src/lib/strings.ts:238` says "see docs/ops/RESTORE-DRILL.md for the checklist".
The file name and §4 stay, so no change.

### Step 3 — Append the contributor checklists to `docs/ops/OPS-CHECKS.md`
**Model:** sonnet — moved text
Append:
- `## Backup engines` — BACKUPS' old "Verifying the engines" intro sentence + checklist,
  verbatim.
- `## Restore drill` — RESTORE-DRILL's old §6 checklist verbatim, plus:
  - the rule "fix the restore path, never the assertion; the only legitimate manifest
    change is excluding a table by name, with a comment saying why" (from old §4 step 2);
  - one line of evidence: "The drill's ability to fail was proven by corrupting a restored
    database by hand: `PRAGMA integrity_check` reported `database disk image is
    malformed`."

### Step 4 — Re-point citations in the publish plan
**Model:** sonnet — two text edits
In `plans/publish-evertold-rewrite-history.md`, the reference table row "Backup freshness" and
Gate 1 step 1 cite "`docs/ops/BACKUPS.md` § 7 Reading the status files". Change both to
"`docs/ops/BACKUPS.md` § Reading the status files". Also check that its references to
"`docs/ops/UPDATE.md` § By hand steps 1, 4–6, 11" still hold after phase 2:
- steps 1 and 4–6 kept their numbers;
- step 11 is now "§ If something goes wrong → Forcing a rebuild".
Edit the "11" mentions (the reference table row and Gate 8 step 3) to name that section.

## Tests
No new test functions. Guards that encode this phase:

| Test | Setup | Expected |
|---|---|---|
| `backend/tests/test_check_links.py` | sections renamed/moved in BACKUPS and RESTORE-DRILL | passes (all in-page and cross-doc anchors fixed) |
| `test_every_repo_path_named_in_docs_exists` / `…just_recipe…` / `…env_var…` | text moved into OPS-CHECKS and RESTORE-DRILL | passes |
| `test_synology_specifics_live_only_in_labelled_sections` | `/volume2` stays under `## On a Synology NAS` | passes |
| `test_every_runbook_opens_with_who_needs_time` / `test_runbooks_are_written_for_any_reader` | both docs + OPS-CHECKS | pass |
| `test_docs_index_lists_every_doc` | no new file | passes |

## Verification
- `just check-fast` — lint + unit tests, both stacks.
- `just privacy-scan` → `0 hits`, and
  `just privacy-scan --message-file plans/publish-evertold-rewrite-history.md` → `0 hits`.
- `git grep -n 'unsubscribe_secret\|link_secret' -- docs/ops/BACKUPS.md` prints nothing, and
  both names appear in `docs/ops/RESTORE-DRILL.md`.
- Read BACKUPS.md §1–§4 as a new Steward: set-up order is clear, and route B is complete in
  one place. Read RESTORE-DRILL §2–§4: run, read, repeat, with no contributor material.
- Strategy end-to-end checks (`plans/publish-ready-docs/strategy-publish-ready-docs.md`
  § End-to-End Verification).
