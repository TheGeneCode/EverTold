# Strategy: Publish-ready docs and comments
**Verify:** `just check-fast`
**Queue:** not fit (phases 2–4 are prose restructures: `check-fast` proves links, anchors, headers and named commands, not that a page reads plainly — read each phase's docs before starting the next; phases 1–2 also need `just test-api-ops`); run each phase with /implement-plan

## Overview
Two jobs to finish before the history rewrite in `plans/publish-evertold-rewrite-history.md`
(Gate 0 rewrites committed HEAD once, so these must be committed first). First, public code
and docs still point readers at the maintainer's private tracking docs, which are gitignored
and dropped from history. Second, the docs a new Steward reads still talk about one
maintainer's machines, and open on technical detail. The end state:
- No tracked file names a private tracking doc, except the maintainer-workflow allowlist.
  A test enforces this.
- Every Steward runbook opens with a short, plain main path.
- Edge cases sit in clearly labelled breakout sections (`If …`, `On a Synology NAS`,
  `helper scripts`) or in a separate doc.
- Contributor-only verification material moves to a new `docs/ops/OPS-CHECKS.md`.
- A guard keeps "the maintainer" out of the runbooks.

Four phases, each sized for one `/implement-plan` session (the split is for session size and
for a human read between prose phases, not for the signal rule).

## Stack Decisions
| Concern | Choice | Why |
|---|---|---|
| Separate strategy vs folding into the publish plan | Separate; the publish plan gains a Gate 0 precondition | The publish plan already has 6 steps and an `opus` step; ~75 files of comment edits plus four doc restructures would break its session size. Nothing here is irreversible. |
| Pointer replacement | Drop the tag; reword only where the sentence needs it | The global rule already put each closed item's lesson in the code or docs. The reasoning stays; only the pointer goes. Mapping each item to a `plans/complete/` folder would cost a lot and add little. |
| Where moved technical detail goes | Contributor checks → new `docs/ops/OPS-CHECKS.md`. Design rationale → `docs/ARCHITECTURE.md` § Deployment & ops. Restore-only detail → `RESTORE-DRILL.md` § Restoring for real | The user's guidance: separate documents or breakouts for edge cases, so the main path stays short |
| Guards | Extend the two existing doc-test files, no new test module | `backend/tests/test_docs_structure.py` already owns the private-docs rule. `backend/tests/test_ops_docs_accuracy.py` already owns the runbook rules (`RUNBOOKS`, Synology guard). |

## Architecture Overview
```
backend/tests/test_docs_structure.py     + private_doc_mentions(), test_no_public_file_names_a_private_tracking_doc   (phase 1)
backend/tests/test_ops_docs_accuracy.py  + maintainer_voice_offenders(), test_runbooks_are_written_for_any_reader      (phase 2)
docs/ops/CHECKPOINTS.md                  rewritten: local, then any ssh test server, then "helper scripts" breakout  (phase 2)
docs/ops/UPDATE.md                       steps 1–6 main path; "If something goes wrong"; "Occasional maintenance"      (phase 2)
docs/ops/DEPLOY.md                       short §1; "If you'd rather not use Cloudflare"; "On a Synology NAS"           (phase 3)
docs/ops/OPS-CHECKS.md                   NEW: contributor checks for compose/scripts/backup/restore changes             (phases 3–4)
docs/ARCHITECTURE.md                     § Deployment & ops absorbs DEPLOY's container internals + Access rationale    (phase 3)
docs/ops/BACKUPS.md                      plain setup path; Windows + Synology breakouts; reference sections last       (phase 4)
docs/ops/RESTORE-DRILL.md                run → read → quarterly → restore for real; sample output + tested runs        (phase 4)
~75 code/config/doc files                comment-only pointer removal                                                   (phase 1)
```

## Infrastructure to Reuse
| Source | What to reuse |
|---|---|
| `backend/tests/test_docs_structure.py` | `PRIVATE_DOCS`, `REPO_ROOT`, the `test_private_docs_are_ignored_and_unlinked` neighbourhood |
| `scripts/check_links.py` `markdown_files` | The `git ls-files --cached --others --exclude-standard` pattern for "published files" |
| `backend/tests/test_ops_docs_accuracy.py` | `RUNBOOKS`, `headings_at`, `synology_offenders` (pattern for a section-aware guard), `_rel` |
| `docs/QUICKSTART.md` § Tested runs | The table shape for RESTORE-DRILL's tested runs |
| `docs/ops/UPDATE.md` § Automatic updates / Synology DSM | Existing labelled-breakout precedent |

## Phase Breakdown
| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `publish-ready-docs-phase-01.md` | Private-doc pointers | Zero private-doc mentions outside the allowlist; guard test | the pending private-tracking-docs change committed (Before queueing) |
| 2 | `publish-ready-docs-phase-02.md` | Checkpoints + Update, any reader | CHECKPOINTS generic for any ssh host; UPDATE main path of 6 steps; maintainer voice gone from all runbooks; voice guard | 1 |
| 3 | `publish-ready-docs-phase-03.md` | Deploy, plain first install | DEPLOY trimmed to the install path; internals to ARCHITECTURE; `OPS-CHECKS.md` created | 2 |
| 4 | `publish-ready-docs-phase-04.md` | Backups + restore drill, plain | BACKUPS and RESTORE-DRILL restructured; contributor checklists moved into `OPS-CHECKS.md` | 3 |

## Before queueing
- Commit the pending working-tree change that makes the tracking docs private (`.gitignore`,
  staged deletions of `docs/BACKLOG.md` and the others, `CONTRIBUTING.md`, the doc edits).
  Phase 1's guard reads `git ls-files`, and a staged-but-uncommitted deletion would make
  `/implement-plan`'s checkpoint commits mix the two changes.

## Deferred / Out of Scope for v1
- Renaming `EVERTOLD_NAS_*` settings or `scripts/nas-*.{sh,ps1}`. Code and config names stay.
  The docs explain that the scripts work with any ssh-reachable Linux server.
- `docs/ops/HARDENING.md`, `docs/API.md`, `docs/ARCHITECTURE.md` beyond § Deployment & ops,
  and `docs/USER-GUIDE.md`: not Steward runbooks, or already plain.
- `plans/complete/**`: archived history, left as written. Open `plans/*.md` describe the
  maintainer's workflow, like `CLAUDE.md`, and are allowlisted.
- Version-pinning claims ("from v1.0.0 on") in the docs. Release-dating is Gate 10 of the
  publish checklist.

## End-to-End Verification
- `just check-fast` green after every phase.
- `just test-api-ops` after phases 1 and 2 (they touch `scripts/`, `Dockerfile` and
  `docker-compose*.yml` comments, plus the ops-marked sudoers-block test that reads
  `UPDATE.md`).
- `just privacy-scan` → `0 hits` after every phase (new prose is about to be published).
- After phase 4:
  - `git grep -nE '\b(BACKLOG|ENGINEERING-IMPROVEMENTS|FUTURE-IDEAS)\b' -- ':!plans' ':!.claude' ':!.gitignore' ':!backend/tests/test_docs_structure.py'`
    prints nothing.
  - `git grep -niE "the maintainer|maintainer's" -- docs/QUICKSTART.md docs/ops docs/CONFIGURATION.md`
    prints nothing.
- Human read, as a new Steward would: `docs/ops/DEPLOY.md`, `docs/ops/UPDATE.md`,
  `docs/ops/BACKUPS.md` and `docs/ops/RESTORE-DRILL.md` top to bottom. Each main path makes
  sense without opening a breakout.
- Then return to `plans/publish-evertold-rewrite-history.md` (its Gate 0 precondition names
  this strategy).
