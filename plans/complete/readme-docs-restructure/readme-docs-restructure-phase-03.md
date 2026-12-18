## Phase Context
Phase 3 of 5. Phase 1 added the link checker (`scripts/check_links.py`, `just lint-docs`,
`test_repository_markdown_has_no_broken_links` in `check-fast`). Phase 2 moved the config and API
sections into `docs/CONFIGURATION.md` and `docs/API.md` (covered by `test_config_docs.py`). This
phase moves the developer manual into `docs/DEVELOPMENT.md`, writes the plain-language
`docs/USER-GUIDE.md` from the screen notes, and folds the Production-shape/Deploy prose into
`docs/ops/DEPLOY.md` §1. Map: `plans/readme-docs-restructure/strategy-readme-docs-restructure.md`.
Run after `readme-docs-restructure-phase-02.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes from
its checkpoint.

# Plan: `docs/DEVELOPMENT.md`, `docs/USER-GUIDE.md`, DEPLOY §1

## Context
After phase 2 the README still holds ~45 KB of developer manual and screen-by-screen notes
written for the author. A would-be Steward needs a guide in plain words: how to set up the elder,
what each person sees, how to get them out of trouble. A contributor needs the recipes, CI and
demo environment in one place that CONTRIBUTING links to.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Setup instructions (canonical, do not duplicate) | `CONTRIBUTING.md` § Development setup (lines 15–28); its line "the README has the full recipe table" must change |
| Forgot-password copy pointing at the README | `frontend/src/lib/strings.ts:97-98` (`forgotPassword.noEmailBody`); comment at `strings.ts:60`; rendered by `frontend/src/routes/forgot-password/+page.svelte:64`; tested by reference (no literal) in `forgotPasswordPage.svelte.test.ts:53,62` |
| Password-reset floor snippet | `docs/API.md` § Accounts and sessions (moved there in phase 2) |
| Container Python | `Dockerfile:43` puts `/app/.venv/bin` on `PATH`; compose service is `app` (`docker-compose.yml:16`), so `docker compose exec app python -c "…"` runs the snippet |
| Routes the guide describes | `frontend/src/routes/` — Journaler `(journaler)/home, write, questions, journal, find, about, export`; Viewer `(viewer)/feed, read/[id], ask, search`; Steward `admin`, `admin/people/[id]`, `admin/audiences`, `admin/backups`, `admin/email`, `admin/voice`, `admin/install`, `admin/import`, `admin/journals/[id]/{facts,prompts,export}`; shared `setup`, `join`, `login`, `forgot-password`, `about-evertold` |
| Vocabulary | `GLOSSARY.md` (use its terms exactly) |
| Elder-first rules the guide must not contradict | `docs/UX-PRINCIPLES.md` |

## Approach
Same as phase 2: a scratch script slices sections by heading, so the developer text moves
verbatim. The User Guide is new prose. It is written from the moved screen notes, but nothing
implementation-level goes in it. Those details move verbatim to DEVELOPMENT § Screen notes, so
nothing is lost. The password-reset snippet gets one home, the User Guide, because the person
who needs it is the Steward. API.md links to it. Rejected: putting the dev manual inside
CONTRIBUTING (it would grow from 3 KB to 28 KB and bury the PR checklist).

## Implementation Steps
**Model profile:** 1 opus · 4 sonnet · 0 haiku

### Step 1 — Slice the README (scratch script)
**Model:** sonnet — mechanical, exact.

Scratch script (session scratchpad, not committed). It slices by heading text, ignoring `#` lines
inside fences, and works on `README.md`:
- **→ `docs/DEVELOPMENT.md`** (create), in this order: `## Development` (body only),
  `### Task recipes` (including the tier prose that follows the table), `### Continuous
  integration` with `#### Reproducing CI locally`, `### Demo environment`, `### Test-state
  checkpoints`, `### Frontend shape`, the `just serve-prod` / `just test-e2e` code block and the
  blank-`EVERTOLD_STATIC_DIR` paragraph from `### Production shape`, `## How the build works`.
- **→ a temporary `docs/_screen-notes.tmp.md`**: `### Steward screens`, `### Journaler screens`,
  `### Viewer screens`, `### Installing it (PWA)`, `### The print keepsake`. Step 3 reads it and
  Step 2 consumes it. Delete it at the end of Step 2.
- **→ `docs/ops/DEPLOY.md`**: the rest of `### Production shape` (FastAPI serves the built SPA,
  `/api/*` wins over the fallback) and the `## Deploy` prose (one container, Dockerfile stages,
  `./data` + `data/attachments/`, entrypoint migrates, quick local compose test, `just smoke`,
  production profile and its sidecars, links to BACKUPS/TRANSCRIPTION). Append it at the end of
  the existing `## 1. What you're building` section, under a `### How the container serves the
  app` subheading. Keep DEPLOY's numbering untouched (phase 5 of the release fixes §10).
- In `README.md`, delete every moved section. Where `## Development` stood, leave: "Developing
  Evertold: start with [CONTRIBUTING.md](CONTRIBUTING.md), then
  [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)." Where the screens stood, leave: "How to use it:
  [docs/USER-GUIDE.md](docs/USER-GUIDE.md)." Where Deploy stood, leave a link to
  `docs/ops/DEPLOY.md`.
- Print bytes removed vs written.

### Step 2 — Shape `docs/DEVELOPMENT.md`
**Model:** sonnet — restructuring moved text with the clarity rules.

File `docs/DEVELOPMENT.md`. Final order:
1. `# Developing Evertold`, one paragraph: who it is for; "Set up first:
   [CONTRIBUTING.md § Development setup](../CONTRIBUTING.md#development-setup)". Delete the
   moved prerequisite/install lines that duplicate CONTRIBUTING. Keep only what CONTRIBUTING
   does not say (two terminals, LAN variants, Windows/Git Bash notes).
2. A short table of contents.
3. `## Task recipes` (table), then `## Verification tiers` (the tier prose). Drop
   agent-workflow wording ("what `/implement-plan` Step 4 and the qa-boundary-tester handoff
   run"). Keep the 600-second rationale as one sentence linking
   `TEST-PERFORMANCE.md#…` (use the real anchor; the checker verifies it). Move the NAS recipes
   (`nas-env`, `nas-deploy`, `nas-logs`, `prod-*`) into their own sub-table, "Deploy helpers",
   with one line: "Optional; see docs/ops/UPDATE.md".
4. `## Continuous integration` (+ `### Reproducing CI locally`), `## Demo environment`,
   `## Test-state checkpoints`, `## Frontend shape`, `## Production build locally` (the moved
   serve-prod block).
5. `## Screen notes` — the implementation-level content from `docs/_screen-notes.tmp.md`,
   **verbatim** under `### Steward screens` / `### Journaler screens` / `### Viewer screens` /
   `### Installing (PWA)` / `### Print keepsake`. Open it with one line: "Implementation notes
   per screen, for contributors. The user-facing version is docs/USER-GUIDE.md." Then delete
   the temp file.
6. `## How Evertold was built`: the moved build-process text, re-pointed to
   `plans/complete/mvp/` in the past tense. Say plainly that `plans/` is internal build history.
7. Fix relative links: the file moved from the root into `docs/`, so `docs/ops/X.md` →
   `ops/X.md`, `frontend/…` → `../frontend/…`, `#demo-environment`-style anchors stay
   in-file. `just lint-docs` finds every miss.
8. `CONTRIBUTING.md` § Development setup: change "the README has the full recipe table" to "the
   full recipe table and the demo environment are in
   [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)".

### Step 3 — Write `docs/USER-GUIDE.md`
**Model:** opus — judgment: turning developer screen notes into plain guidance for a non-developer without losing or inventing behaviour.

Self-contained brief for the escalated agent:
- **Read first:** `docs/_screen-notes.tmp.md` (the moved README
  sections Steward/Journaler/Viewer screens, Installing it (PWA), The print keepsake — if Step 2
  already deleted it, read `docs/DEVELOPMENT.md` § Screen notes instead);
  `GLOSSARY.md`; `docs/UX-PRINCIPLES.md`;
  `docs/API.md` § Accounts and sessions (the Password reset paragraph and snippet). Check a
  screen's real wording in `frontend/src/lib/strings.ts` when the guide quotes a button or
  heading.
- **Write:** `docs/USER-GUIDE.md`, ~12–18 KB.
- **Reader:** the tech-comfortable family member who will run Evertold and teach a parent to use
  it. Not a developer. Plain words, second person, short sentences, no API paths, no component
  names, no env variables except where a Steward must set one (then link
  `CONFIGURATION.md#…`). Use GLOSSARY terms exactly (Steward, Journaler, Viewer, Entry, Prompt,
  claim link, audience…). Say "your server", never "the NAS".
- **Sections (in this order):** `# Evertold user guide` + one paragraph on who does what ·
  `## The three roles` (Steward, Journaler, Viewer; one person can hold more than one) ·
  `## First run: become the Steward` (setup code from the server log or
  `EVERTOLD_SETUP_CODE`) · `## Add a Journaler and get them signed in` (claim link / QR, one tap,
  never a password, why there is no session expiry on their device) ·
  `## Put Evertold on the phone` (install as an app: iPhone/iPad Share → Add to Home Screen;
  Android/desktop install prompt; the `/admin/install` help screen; HTTPS needed except on
  localhost) · `## What the Journaler sees` (Today's question, writing, autosave, offline, photos,
  voice recording if switched on, answering a family question, their own life facts, the trash) ·
  `## Who can read what` (default audience per journal, the per-entry override, private entries
  the Steward cannot read) · `## Invite family as Viewers` (feed, reading, reactions, asking a
  follow-up question, search) · `## Questions and life facts` (how prompts are personalised,
  fan-out preview, cadence) · `## Email` (what emails go out, unsubscribe; works with mail off) ·
  `## Voice and transcription` (switches on `/admin/voice`; link `ops/TRANSCRIPTION.md`) ·
  `## Backups` (the backup status screen; "the family's memories live in one file — set up
  backups before you invite anyone", link `ops/BACKUPS.md`) · `## Export, import and the print
  keepsake` · `## Removing someone, and the trash` (soft delete, 30 days) ·
  `## Locked out of the Steward account` (email reset first; then the server command, below) ·
  `## Getting help` (the help contact, the About screen `/about-evertold`).
- **Locked-out command:** move the Password-reset snippet here from `docs/API.md` and give
  both forms. Running Docker Compose, from the folder holding `docker-compose.yml`:
  ```sh
  docker compose exec app python -c "
  from evertold.auth.passwords import hash_password
  from evertold.db import session_scope
  from evertold.models import Person
  with session_scope() as s:
      p = s.query(Person).filter_by(display_name='Sam').one()
      p.password_hash = hash_password('YOUR_NEW_PASSWORD')
      s.commit()
  "
  ```
  and the dev form (`cd backend && uv run python -c "…"`). Say: replace `Sam` with the Steward's
  display name, and choose a new password. In `docs/API.md`, replace the moved snippet with one
  sentence linking `USER-GUIDE.md#locked-out-of-the-steward-account`.
- **Images:** leave one HTML comment at each spot a phase-4 screenshot belongs:
  `<!-- screenshot: journaler-today -->` (What the Journaler sees), `journaler-write` (same
  section, after writing), `viewer-reading` (Invite family as Viewers), `steward-people` (Add a
  Journaler). Phase 4 replaces each with an image.
- **Accuracy:** describe only behaviour the screen notes or the code show. If the notes and the
  code disagree, follow the code and mention the mismatch in the step's report.

### Step 4 — Re-point the forgot-password copy and README references in code
**Model:** sonnet — small edits; the existing component test covers the render.

- `frontend/src/lib/strings.ts:98` → `"Ask whoever manages this Evertold to run the password
  reset command on the server. It's in the Evertold user guide (docs/USER-GUIDE.md), under
  "Locked out of the Steward account"."` Keep the existing quote style. Escape the inner
  double quotes, or use the curly quotes the file already uses elsewhere.
- `strings.ts:60` comment "(README.md § Auth)" → "(docs/API.md § Accounts and sessions)".
- `frontend/src/lib/strings.copy.test.ts:290` comment "(README.md:148)" → "(docs/CONFIGURATION.md,
  `EVERTOLD_PURGE_ENABLED`)".
- Grep the repo outside `plans/complete/`, `node_modules`, `.venv` for `README` in `*.py *.ts
  *.svelte justfile *.yml *.sh *.ps1`. Re-point every comment that cites a section now moved.
  Known: `backend/tests/test_ci_workflow.py:329` message "README documents Node 24+" →
  "CONTRIBUTING documents the .nvmrc Node pin"; `test_ci_workflow.py:493` docstring and
  `justfile:528` ("README.md, docs/UX-AUDIT.md …") → "docs/DEVELOPMENT.md, docs/UX-AUDIT.md …".

### Step 5 — Guard run
**Model:** sonnet — run and fix.

`just lint-docs` → `0 broken links` (expect several relative-path fixes in DEVELOPMENT.md and
DEPLOY.md). `cd frontend && npx vitest run src/routes/forgot-password` → green. Confirm the
README no longer contains `### Steward screens`, `### Task recipes` or `## Deploy` (it keeps
only the head, the pitch and the decisions table, which phase 5 rewrites).

## Tests
No new test file: this phase moves prose. The guards from phases 1–2 are the tests.

| Test | Setup | Expected |
|---|---|---|
| `test_repository_markdown_has_no_broken_links` (phase 1) | new DEVELOPMENT/USER-GUIDE/DEPLOY links | `[]` |
| `test_config_docs.py` (phase 2) | unchanged CONFIGURATION.md | green |
| `forgotPasswordPage.svelte.test.ts` (existing) | new `noEmailBody` string | renders it in both no-email states |
| Mapping spot-check (manual, Step 5) | distinctive sentence from each moved section, e.g. "`/api/*` always wins over the fallback", "A checkpoint is a verified snapshot" | found in DEPLOY.md / DEVELOPMENT.md |

## Verification
- `just lint-docs` → `0 broken links`.
- `cd frontend && npx vitest run src/routes/forgot-password` while iterating.
- `just check-fast` once at the end.
- Read-through checklist for `docs/USER-GUIDE.md`, done by reading it as a non-developer:
  no API path, component name or "NAS"; every GLOSSARY term used exactly; the four
  `<!-- screenshot: … -->` markers present; the locked-out command present in Docker form.
