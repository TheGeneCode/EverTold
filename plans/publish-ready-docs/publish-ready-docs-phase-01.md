# Plan: Remove pointers to the private tracking docs

## Phase Context
Phase 1 of 4 (index: `plans/publish-ready-docs/strategy-publish-ready-docs.md`). Nothing
earlier in this strategy. The tracking docs (`docs/BACKLOG.md`,
`docs/ENGINEERING-IMPROVEMENTS.md`, `docs/FUTURE-IDEAS.md`, `docs/archive/`) are already
gitignored and will be dropped from history at publish. This phase removes every public
pointer into them and adds a guard.
Run after the "Before queueing" commit in the strategy file. Sized for one `/implement-plan`
session; if interrupted, re-run `/implement-plan <this file>` — it resumes from its checkpoint.

## Context
About 140 comments, docstrings and doc lines cite those docs by item number
(`(BACKLOG #28)`, `` `BACKLOG.md` item 8 ``, `docs/ENGINEERING-IMPROVEMENTS.md #16`), and
about 25 more name them in prose ("ticketed to `docs/FUTURE-IDEAS.md`"). A public reader
cannot follow any of them. The reasoning around each pointer is already in place; only the
pointer has to go.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Private-doc list, repo root, neighbouring guard | `backend/tests/test_docs_structure.py` (`PRIVATE_DOCS`, `REPO_ROOT`, `test_private_docs_are_ignored_and_unlinked`) |
| "Published files" listing (tracked + untracked, not ignored) | `scripts/check_links.py::markdown_files` (same `git ls-files` flags, without the `*.md` filter) |
| Public wording precedent for "where defects/ideas live" | `CONTRIBUTING.md` ("open issues", "search existing issues first") |
| Public home for the search-gate measurements | `backend/tests/test_large_journal_perf.py` |

## Approach
First add the guard (Step 1). Its failure output is the worklist. Then edit by area
(Steps 2–5), with one rule set:

- **A. Tag.** A pointer used as a provenance tag is deleted, and the punctuation repaired.
  Covers `(BACKLOG #N)`, `— BACKLOG #N`, a leading `BACKLOG #N:` in a docstring, `item N`
  in parentheses, `(docs/ENGINEERING-IMPROVEMENTS.md #16)` and
  `(BACKLOG: main admin page)`. Example: `Only `/forgot` mints `password_reset` links
  (BACKLOG #33), so …` → `Only `/forgot` mints `password_reset` links, so …`. This is
  ~80% of hits.
- **B. Load-bearing.** Where the number is a noun in the sentence ("the fix for `<ref>`",
  "the thing `<ref>` is about"), replace it with the short defect description given in the
  step tables below. `<ref>` in this plan stands for whatever tracker pointer is on that
  line now.
- **C. Present tense about a fixed defect.** After removing a leading tag, rewrite present
  tense to past ("nothing guards" → "nothing used to guard") so the comment does not read
  as an open bug.
- **D. Deferred features.** "`docs/FUTURE-IDEAS.md` item N (X)" / "ticketed in
  `docs/FUTURE-IDEAS.md`" → "X, a possible future feature" / "deferred to a later release".
- **E. "Where defects live".** "belongs in `docs/BACKLOG.md`" → "belongs in an issue".

Never delete the reasoning around a pointer. Never edit a line in `plans/`, `.claude/`,
`.gitignore` or `backend/tests/test_docs_structure.py`'s `PRIVATE_DOCS`.

Rejected: replacing each pointer with a `plans/complete/<n> - <slug>/` link. Mapping 50
item numbers to plan folders is costly, and the comments already say why.

## Implementation Steps
**Model profile:** 0 opus · 6 sonnet · 0 haiku

### Step 1 — Guard: no public file names a private tracking doc
**Model:** sonnet — small pure helper + one repo-wide test, modelled on the neighbouring guard
`backend/tests/test_docs_structure.py`:
- Add `import re` and `import subprocess` to the imports.
- After `PRIVATE_DOCS`, add:
  ```python
  # Naming a private tracking doc is fine only where it describes the maintainer's local
  # workflow or drops those files from history. Anywhere else the reader meets a pointer
  # they cannot follow (the docs are gitignored and absent from the public history).
  _PRIVATE_DOC_NAME = re.compile(r"\b(?:BACKLOG|ENGINEERING-IMPROVEMENTS|FUTURE-IDEAS)\b")
  _MENTION_ALLOWED = frozenset(
      {".gitignore", "CLAUDE.md", "backend/tests/test_docs_structure.py", "scripts/publish_rewrite.sh"}
  )
  _MENTION_ALLOWED_PREFIXES = ("plans/", ".claude/")


  def private_doc_mentions(rel: str, text: str) -> list[str]:
      """`rel:line` for every line of `text` naming a private tracking doc; [] when `rel` is allowed.

      >>> private_doc_mentions("docs/x.md", "see docs/BACKLOG.md\\nfine")
      ['docs/x.md:1']
      """
      if rel in _MENTION_ALLOWED or rel.startswith(_MENTION_ALLOWED_PREFIXES):
          return []
      return [
          f"{rel}:{number}"
          for number, line in enumerate(text.splitlines(), start=1)
          if _PRIVATE_DOC_NAME.search(line)
      ]


  def _published_files() -> list[str]:
      """Repo-relative paths a clone would carry: tracked + untracked, never gitignored."""
      out = subprocess.run(
          ["git", "-C", str(REPO_ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
          capture_output=True, check=True,
      ).stdout.decode("utf-8")
      return sorted(rel for rel in out.split("\0") if rel and (REPO_ROOT / rel).is_file())
  ```
  `scripts/publish_rewrite.sh` is allowlisted ahead of time: the publish plan's Step 3
  creates it with the private docs in `DROP_PATHS`.
- New test after `test_private_docs_are_ignored_and_unlinked`:
  ```python
  def test_no_public_file_names_a_private_tracking_doc() -> None:
      hits: list[str] = []
      for rel in _published_files():
          try:
              text = (REPO_ROOT / rel).read_text(encoding="utf-8")
          except UnicodeDecodeError:
              continue  # binary (images, fonts)
          hits.extend(private_doc_mentions(rel, text))
      assert hits == [], f"name a private tracking doc (drop the pointer, keep the reasoning): {hits}"
  ```
- Pure cells: see Tests. Run this file once now. The repo-wide test is expected to fail
  and list ~165 `path:line` entries; that list is Steps 2–5's worklist.

### Step 2 — Backend source and migrations
**Model:** sonnet — rule-driven comment edits; the Step 1 guard catches misses
Files: every hit under `backend/src/` and `backend/alembic/`, plus
`backend/pyproject.toml:72`. Apply rule A unless the table says otherwise.

| File:line | Change |
|---|---|
| `backend/src/evertold/auth/sessions.py:136` | "The fix for `<ref>`." → "The fix for phantom devices." |
| `backend/src/evertold/auth/sessions.py:36` | "(user decision, 2026-09-04; `<ref>`)." → "(user decision, 2026-09-04)." |
| `backend/src/evertold/auth/sessions.py:145` | "a Steward's rename (`<ref>`)" → "a Steward's rename" |
| `backend/src/evertold/api/auth.py:518` | "— the thing `<ref>` is about." → "— the phantom-device bug (one `device_session` row per sign-in, not per device)." |
| `backend/src/evertold/people/service.py:755` | "which is `<ref>`" → "which is the phantom-device count" |
| `backend/src/evertold/people/service.py:296` | "`<ref>` (multi-journaler collaboration)" → "multi-journaler collaboration, a possible future feature," (rule D) |
| `backend/src/evertold/search/service.py:51` | "Measurements: `<ref>`." → "Measurements: `backend/tests/test_large_journal_perf.py`." |
| `backend/src/evertold/reactions/emoji.py:5` | "`docs/FUTURE-IDEAS.md` keeps comments deferred" → "comments are deliberately deferred" (fix the capitalisation of the sentence) |
| `backend/src/evertold/config.py:13` | "copied before `<ref>`" → "copied before dev-only surfaces were refused in production" |
| `backend/alembic/versions/89987affba45_add_device_session_key_and_revoke_reason.py:3` | "both for `<ref>` — one" → "both for the phantom-device fix — one" |
| `backend/alembic/versions/b4e8d2a61c95_scrub_link_job_urls.py:3` | "One-way data scrub for `<ref>`:" → "One-way data scrub:" |
| `backend/alembic/versions/f1d74718b35f_add_reaction.py:3` | "One emoji, from one person, on one entry — `<ref>`, reactions half." → "One emoji, from one person, on one entry." |

Migration files: docstring/comment text only. Never touch `revision`, `down_revision` or code.

### Step 3 — Backend tests
**Model:** sonnet — rule-driven docstring/comment edits
Files: every hit under `backend/tests/` except `test_docs_structure.py`. Rule A, plus:

| File:line | Change |
|---|---|
| `backend/tests/test_config.py:723` | section rule `# --- <ref>: dev-only surfaces refused on https deployments ---…` → `# --- Dev-only surfaces refused on https deployments ---…` (keep the dash fill to the same width) |
| `backend/tests/test_justfile_quiet_wrapper.py:4` | "`<ref>`: it used to expand" → "It used to expand" |
| `backend/tests/test_ops_compose.py:401` | "(see `<ref>`)" → delete the parenthetical |
| `backend/tests/test_large_journal_perf.py:3` | "`<ref>`: every REST list used to be" → "Every REST list used to be" |
| `backend/tests/test_large_journal_perf.py:233` | "(`<ref>`)" → delete |
| `backend/tests/test_list_bounds_audit.py:1` | "— `<ref>`'s audit." → "— the list-bounds audit." |
| `backend/tests/test_admin_api.py:436` | "`<ref>`: a Steward reading" → "The phantom-device bug: a Steward reading" |
| docstrings that begin `<ref>: …` (`test_admin_prompts.py:394`, `test_prompt_authoring.py:306`, `test_sync_api.py:873`, `test_sync_public_prompts.py:779`, `test_sync_viewer_prompts.py:689,707`, `test_viewer_asks.py:229`, `test_export_api.py:249`) | drop the prefix, capitalise the next word (rule C if it describes the old defect in present tense) |

### Step 4 — Frontend source, unit tests and e2e
**Model:** sonnet — rule-driven comment and test-title edits
Files: every hit under `frontend/src/` and `frontend/e2e/`. Rule A, plus:

| File:line | Change |
|---|---|
| `frontend/src/lib/sync/entries.test.ts:183` | "Regression coverage for `<ref>`'s mirror-level half:" → "Regression coverage for the local half of the publish/visibility ordering race:" |
| `frontend/src/lib/sync/entries.test.ts:196-199` | Replace "This closes the *local* half of #18. The pull-vs-local half — … — is still open; see `<ref>`." with "This covers the *local* half. The pull-vs-local half — a `syncPull` response landing mid-sequence via `mirror.ts`'s `applyPull`, which writes to the same row outside this lock — is closed by `applyPull` parking unacked pulls (`mirror/deferred.test.ts`)." The old text is stale: `db.ts` and `mirror/deferred.test.ts` show that half is fixed. |
| `frontend/src/lib/viewer/journalSwitch.ts:11-12` | "which covered exactly the one route `<ref>` named and silently omitted `/read/[id]` (`<ref>`)." → "which covered the journal's own screen and silently omitted `/read/[id]`." |
| `frontend/src/lib/viewer/journalSwitch.ts:33` | delete the sentence "This is the case `<ref>` settled." |
| `frontend/src/lib/viewer/journalSwitch.test.ts:40` | "The whole of `<ref>` was a route nobody remembered to add" → "An earlier bug was exactly this: a route nobody remembered to add" |
| `frontend/src/routes/(viewer)/+layout.svelte:56` | "exactly the divergence `<ref>` was." → "exactly the divergence that once sent a question to the wrong grandparent." |
| test titles ending `(<ref>)` (`journalSwitch.test.ts:13,17`, `viewerShell.svelte.test.ts:136,154`) | drop the suffix from the title string |
| `frontend/src/lib/viewer/viewerShell.svelte.test.ts:204` | "(`<ref>`, user decision 2026-09-08)" → "(user decision 2026-09-08)" |
| `frontend/e2e/admin-guard.spec.ts:5` | "`<ref>`: nothing under routes/admin/ guards against" → "Regression: nothing under routes/admin/ used to guard against" |
| `frontend/e2e/shell-guard.spec.ts:7`, `frontend/src/lib/strings.copy.test.ts:289`, `frontend/src/lib/components/PasswordField.svelte.test.ts:7` | drop the leading `<ref>:`, then apply rule C |
| `frontend/e2e/ux-rules.spec.ts:205` | "UX-PRINCIPLES §10 and §19, and `<ref>`." → "UX-PRINCIPLES §10 and §19." |
| `frontend/src/lib/shell/stickyHeader.ts:18`, `frontend/src/lib/components/VisibilityOverride.svelte:28`, `frontend/src/lib/components/VisibilityOverride.svelte.test.ts:10`, `frontend/src/lib/journaler/answerAudience.ts:25`, `frontend/src/lib/strings.ts:562` | rule D ("the redesign ticketed in `docs/FUTURE-IDEAS.md`" → "a possible future redesign") |
| `frontend/src/lib/admin/adminPage.svelte.test.ts:116`, `frontend/src/lib/admin/people/relationships.test.ts:12` | drop ` (BACKLOG: main admin page)` from the title |

`strings.ts` is the copy module: the hit is a code comment, never a user-visible string.
Confirm that before editing.

### Step 5 — Root config, scripts, compose and internal docs
**Model:** sonnet — rule-driven edits
Files: `.gitattributes:12`, `Dockerfile:39`, `justfile:14,98`, `docker-compose.yml:12-13,20`,
`docker-compose.prod.yml:34,132`, `scripts/compose-smoke.sh:14`, `scripts/entrypoint.sh:5`
— rule A. Plus:
- `docker-compose.yml:10-13`: "— the NAS runs several apps' deploy clones side by side, and
  Compose … (see `<ref>`)." → "— a server may run several apps' deploy clones side by side,
  and Compose …". This drops the pointer and the maintainer-specific "the NAS".
- `docs/TEST-PERFORMANCE.md`:
  - lines 4–5 → "Product defects and new capability are tracked as issues."
  - line 20 → "`T`-prefixed IDs are local to this document."
  - lines 42, 323, 324, 362, 378, 399: the defect pointers become descriptions — the
    outbox-claim-timeout race, and the publish/visibility ordering race.
  - line 415: rule E.
  - line 696: "Do not touch `<ref>` or any test that exists to reproduce a known race." →
    "Do not touch any test that exists to reproduce a known race."
- `docs/UX-AUDIT.md:235,236,245,252` — "Ticketed, not fixed: `docs/FUTURE-IDEAS.md` › "X"" →
  "Deferred to a later release: X"; "ticketed to `docs/FUTURE-IDEAS.md`" → "deferred to a
  later release".
- `docs/RESEARCH.md:20,121` — rule D ("`docs/FUTURE-IDEAS.md`, not v1" → "deferred past v1").
- `docs/plan-notes.md:139` — "(`<ref>`, closed 2026-08-25.)" → delete the parenthetical.

Then run the Step 1 test. It must pass with no allowlist change. If a hit remains in a file
this plan did not foresee, apply rules A–E. Never add to `_MENTION_ALLOWED`.

### Step 6 — Close the local tracker entry (gitignored, local only)
**Model:** sonnet — file move of one section
In `docs/BACKLOG.md`, move the open section about public code citing the tracking docs to
the top of `docs/archive/BACKLOG-2026.md`, per the archive's convention. Add a closing line:
"Closed <today>: pointers removed; `test_no_public_file_names_a_private_tracking_doc`
guards it." Both files are gitignored. Never quote their content in a commit message or
public file.

## Tests
In `backend/tests/test_docs_structure.py` (pure cells on `private_doc_mentions`, no fixtures):

| Test | Setup | Expected |
|---|---|---|
| `test_private_doc_mentions_flags_each_name` (parametrize `BACKLOG`, `ENGINEERING-IMPROVEMENTS`, `FUTURE-IDEAS`) | `("src/a.py", f"x\n# see {name} #3\n")` | `["src/a.py:2"]` |
| `test_private_doc_mentions_ignores_lowercase_word` | `("docs/a.md", "the backlog of work")` | `[]` |
| `test_private_doc_mentions_allows_workflow_paths` (parametrize `.gitignore`, `CLAUDE.md`, `plans/x.md`, `.claude/CLAUDE.md`, `scripts/publish_rewrite.sh`) | text `"docs/BACKLOG.md"` | `[]` |
| `test_private_doc_mentions_needs_word_boundary` | `("a.md", "XBACKLOGS")` | `[]` |
| `test_no_public_file_names_a_private_tracking_doc` | real repo | `[]` |

## Verification
- `just check-fast` — lint + unit tests, both stacks. Covers the guard, the renamed test
  titles, and confirms the comment edits broke no syntax.
- `just test-api-ops` — required: this phase touches `scripts/`, `Dockerfile` and
  `docker-compose*.yml`.
- `just privacy-scan` → `0 hits`.
- `git grep -nE '\b(BACKLOG|ENGINEERING-IMPROVEMENTS|FUTURE-IDEAS)\b' -- ':!plans' ':!.claude' ':!.gitignore' ':!backend/tests/test_docs_structure.py'`
  prints nothing.
- `git diff --stat` touches no file under `plans/complete/`.
