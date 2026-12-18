## Phase Context
Phase 5 of 5. Phases 1–4 built the guards (`scripts/check_links.py` + `just lint-docs`,
`test_config_docs.py`, `test_docs_structure.py`), moved every reference section into
`docs/CONFIGURATION.md`, `docs/API.md`, `docs/DEVELOPMENT.md`, `docs/USER-GUIDE.md` and
`docs/ops/DEPLOY.md` §1, and committed four screenshots in `docs/images/`. The README still
has its old head, pitch and "Locked-in decisions" table, plus pointer lines left by the moves.
This phase writes the stranger-facing README, the `docs/README.md` index, moves the decisions
table, de-stales the last references, and proves nothing was lost. Index + section map:
`plans/readme-docs-restructure/strategy-readme-docs-restructure.md`.
Run after `readme-docs-restructure-phase-04.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes from
its checkpoint.

# Plan: Stranger-facing README, docs index, final sweep

## Context
The README opens with "Working title" and "Status: scaffolding in progress", claims v1 has no
voice or photos (both shipped), and links `plans/mvp/`. A would-be Steward should learn from the
first screen what Evertold is, who it is for, what it costs, what they need, and where to go
next. A would-be contributor should find their path in one more click.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Current README (head, pitch, decisions table, pointer lines) | `README.md` |
| Old README for the loss check | `git show a5c8a4b:README.md` |
| Version | `backend/src/evertold/__init__.py` (`__version__`) |
| Quickstart facts | `.env.example` (`EVERTOLD_COOKIE_SECURE`, `EVERTOLD_PUBLIC_BASE_URL`, `EVERTOLD_DEV_BIND`), `docker-compose.yml` (dev port `8081`), setup code minted + logged when `EVERTOLD_SETUP_CODE` is unset (`docs/CONFIGURATION.md`) |
| Root policy docs | `LICENSE` (AGPL-3.0-or-later), `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `CHANGELOG.md` |
| Feature evidence | `plans/complete/` folder names + `frontend/src/routes/` (see Step 2) |
| Doc guard file to extend | `backend/tests/test_docs_structure.py` (phase 4) |
| Next phase's prompt (gets "Notes for future plans") | `plans/public-release/phase-05-ops-docs-accuracy.md` |

## Approach
Write the README from scratch against a fixed outline and a byte budget enforced by a test.
Every feature claim is checked against a route or a completed plan. Everything the README no
longer says already lives in `docs/`, and a scripted paragraph-level comparison against the old
README proves it. Rejected: trimming the old README in place, because its order and voice are
the author's, not a stranger's.

## Implementation Steps
**Model profile:** 1 opus · 5 sonnet · 0 haiku

### Step 1 — Move the decisions table to ARCHITECTURE; de-stale §Milestones
**Model:** sonnet — move plus a short rewrite.

- Cut the `## Locked-in decisions (v1)` table from `README.md` and
  insert it in `docs/ARCHITECTURE.md` as `## Product decisions (v1)`,
  directly before `## System overview`. Edits: "Family NAS via Docker Compose + Cloudflare
  Tunnel" → "Any always-on machine with Docker Compose (a home NAS is the reference install);
  Cloudflare Tunnel as the documented ingress"; drop the Hostinger sentence. Fix links for the
  new location. The "Full rationale with sources: …" doc-links line under the table is not
  moved: `docs/README.md` (Step 3) replaces it.
- `docs/ARCHITECTURE.md` § Milestones (line ~629): rewrite the three bullets as the current
  state in ≤6 lines. The MVP loop shipped, and so did phases 9–13 (search, export/import,
  email, ops/backups, elder-UX audit). Since then: photos, voice capture + transcription,
  reactions, multi-role people, removing people, public/private questions, Steward password
  reset. Keep the two e2e spec links. Link `../plans/complete/` as the build history. No other
  ARCHITECTURE changes.

### Step 2 — Write the new `README.md`
**Model:** opus — judgment: the project's front door for a non-developer, under a byte budget, with every claim checked.

Self-contained brief for the escalated agent:
- **Read first:** current `README.md` (what remains: head, pitch,
  pointer lines); `docs/USER-GUIDE.md` headings (`grep -n '^#'`); `docs/README.md` if Step 3
  ran; `.env.example` lines for `EVERTOLD_COOKIE_SECURE`, `EVERTOLD_PUBLIC_BASE_URL`,
  `EVERTOLD_DEV_BIND`; `docker-compose.yml` (published port); `GLOSSARY.md`.
- **Write:** replace `README.md` entirely. **≤ 12 KB** (a test fails
  above 14 000 bytes). Plain words, short sentences, GLOSSARY terms exactly, "your server" not
  "the NAS", no "future-you".
- **Outline, in order:**
  1. `# Evertold`, then the three badges on one line: the existing CI and E2E badges (keep their
     current `TheGeneCode/EverTold` URLs; the release's phase 6 re-points them), plus a licence
     badge `[![Licence: AGPL-3.0](https://img.shields.io/badge/licence-AGPL--3.0-blue)](LICENSE)`.
  2. One sentence: what it is. ("A private, self-hosted app that helps an older family member
     record their life stories, a question at a time, and share them with the family.")
  3. The first screen must answer **what / who for / cost / what you need / where next**. Write
     a 4–5 line block right under the description: *Who it's for* (families; one
     tech-comfortable person, the Steward, runs it so the elder never manages accounts) · *Cost*
     (free, AGPL-3.0; you supply the machine) · *You need* (an always-on computer with Docker;
     optional: a domain + Cloudflare Tunnel to reach it from outside your home, an SMTP relay
     for email) · *Start here* (links to Quickstart below and `docs/USER-GUIDE.md`).
  4. Screenshots: `journaler-today` and `journaler-write` (phone) side by side, then
     `viewer-reading` or `steward-people` (desktop). Use `<img src="docs/images/….png"
     alt="…" width="…">` with the alt text from the User Guide. Two to three images, not four,
     to keep the first screens short.
  5. `## Why`: the elder answers one gentle question at a time, typed or spoken; family read
     what is shared with them and ask follow-ups. Subscription services charge every year,
     keep your family's stories on their servers, and stop when you stop paying. Evertold runs
     on your own machine, has no subscription, keeps working offline, and lets you take a
     complete archive with you any time. **No prices, no competitor names.**
  6. `## What it does`: a bullet list (≤ 14 bullets, one line each), **only** features with
     evidence. Verify each before writing it and drop any you cannot confirm:
     Today's question on a schedule, personalised from life facts (`(journaler)/home`,
     `(journaler)/about`, `admin/journals/[id]/facts`, `admin/journals/[id]/prompts`) ·
     typed answers with autosave, working offline and syncing later (`(journaler)/write`,
     `src/lib/sync/`) · photos with captions (`plans/complete/photos-on-entries/`) · voice
     answers with private on-server transcription, optional (`plans/complete/voice-capture-transcription/`,
     `admin/voice`) · who-can-read-what per journal and per entry, private entries
     (`admin/audiences`) · Viewers read a feed, react, and ask follow-up questions (`(viewer)/feed`,
     `(viewer)/ask`, `plans/complete/17 - entry-reactions/`, `plans/complete/16 - question-waiting/`) ·
     search (`(journaler)/find`, `(viewer)/search`) · export a complete archive, and import it
     (`(journaler)/export`, `admin/journals/[id]/export`, `admin/import`) · print keepsake
     (User Guide section) · email nudges, digests and answer notices, all optional (`admin/email`) ·
     installable on phones and computers as an app (`admin/install`) · backup status for the
     Steward (`admin/backups`) · soft delete with a 30-day trash. Link the User Guide once at the
     end of the list.
  7. `## Quickstart (try it on your computer)`: 5 lines inline, verified against `.env.example`
     and `docker-compose.yml`:
     ```sh
     git clone https://github.com/TheGeneCode/EverTold.git evertold && cd evertold
     cp .env.example .env
     docker compose up -d --build
     docker compose logs app | grep -i "setup code"
     ```
     then "Open http://localhost:8081 and enter the setup code to become the Steward." Check
     the log wording (`grep -rn "setup code" backend/src/evertold`), the port, and whether plain
     http on localhost needs `EVERTOLD_COOKIE_SECURE=0` in `.env`. Fix the lines to match what
     the code does. Then: "Running it for your family (domain, tunnel, backups):
     [docs/ops/DEPLOY.md](docs/ops/DEPLOY.md)." Then one bold line: "Your family's memories live
     in one database file. Set up [backups](docs/ops/BACKUPS.md) before you invite anyone."
  8. `## Privacy`: self-hosted; no analytics, trackers or CDN assets; nothing leaves your server
     except email you configure and the tunnel you choose; the Steward cannot read a Journaler's
     private entries; export always works. Link `SECURITY.md` and `docs/ops/HARDENING.md`.
  9. `## Documentation`: 6–8 lines, the docs a stranger needs first (User Guide, Deploy,
     Configuration, Backups, API, Development), then "Everything else:
     [docs/README.md](docs/README.md)".
  10. `## Contributing, security, licence`: three lines. CONTRIBUTING + Code of Conduct;
      SECURITY.md for private vulnerability reports; AGPL-3.0-or-later, with "if you run a
      modified copy for others, set `EVERTOLD_SOURCE_URL` to your fork so the About screen
      offers your source (AGPL §13)". Phase 3 required that `EVERTOLD_SOURCE_URL` stays named
      in the README.
- **Must not appear:** "Working title", "Status:", "scaffolding", `plans/mvp`, any pointer lines
  left by phases 2–3 (their content is now in the Documentation section).

### Step 3 — `docs/README.md` index
**Model:** sonnet — specified list.

New file `docs/README.md`: `# Evertold documentation`, then four
`##` groups. Each entry is one line: link — who it is for, what it answers.
- **Using Evertold**: `USER-GUIDE.md` (Stewards and the family they teach).
- **Running it**: `ops/DEPLOY.md`, `CONFIGURATION.md`, `ops/BACKUPS.md`, `ops/UPDATE.md`,
  `ops/RESTORE-DRILL.md`, `ops/TRANSCRIPTION.md`, `ops/VPS-MIGRATION.md`, `ops/HARDENING.md`
  (security record), `../SECURITY.md`.
- **Contributing**: `../CONTRIBUTING.md`, `DEVELOPMENT.md`, `API.md`, `ARCHITECTURE.md`,
  `UX-PRINCIPLES.md` (binding for UI work), `../GLOSSARY.md`, `BACKLOG.md`,
  `ENGINEERING-IMPROVEMENTS.md`, `FUTURE-IDEAS.md`, `ops/CHECKPOINTS.md` (test-state snapshots
  for developers), `../CHANGELOG.md`.
- **Internal design records (not user docs)**, opening with one line: "Kept for history and
  rationale. They describe how decisions were reached, may be out of date, and are not
  instructions." Then `RESEARCH.md`, `UX-AUDIT.md`, `TEST-PERFORMANCE.md`, `plan-notes.md`,
  `archive/`, `../plans/` (build plans; `../plans/complete/` is finished work).
Any `docs/**/*.md` not listed above that exists at implementation time goes in the right group.
The Step 4 test enforces it.

### Step 4 — Extend `backend/tests/test_docs_structure.py`
**Model:** sonnet — small pure tests.

Add to `backend/tests/test_docs_structure.py`:
`README_MAX_BYTES = 14_000` (the target is 12 KB; the cap leaves room for growth) and
`STALE_README_PHRASES = ("Working title", "scaffolding", "plans/mvp")`. Tests are in the Tests
table. Pure file reads. To find link targets, use the phase-1 module (load
`scripts/check_links.py` as `test_check_links.py` does and call `links()`). Do not copy its
regex.

### Step 5 — Stale-reference and clarity sweep
**Model:** sonnet — grep-driven edits.

- `.claude/CLAUDE.md` § Project status (2 sentences): "Greenfield.
  The build proceeds through the phased prompts in `plans/mvp/`" → "v1 is feature-complete;
  `plans/complete/` holds the build history. New work is planned with `/plan-feature` into
  `plans/`." Change nothing else in that file.
- Grep outside `plans/complete/`, `node_modules`, `.venv` for `plans/mvp`, `Working title`,
  `scaffolding`, `README.md#`, "in the README", "the README's": fix each live reference.
  `docs/UX-AUDIT.md` is an internal record, so fix links only.
- Clarity pass over `README.md`, `docs/README.md`, `CONTRIBUTING.md`, and the intro paragraphs
  of `docs/CONFIGURATION.md`, `docs/API.md`, `docs/DEVELOPMENT.md`, `docs/USER-GUIDE.md`: short
  sentences, GLOSSARY terms exactly, "your server" for any host, every command copy-pasteable
  (no `$` prompts, no `…` placeholders without saying what to put there).
- Mark phase 4 done in `plans/public-release/README.md`'s phase table (append ` ✓` to its
  Outcome, as phases 1–2 have).

### Step 6 — Prove nothing was lost; hand off to the release's phase 5
**Model:** sonnet — scripted comparison plus a judgment read of the misses.

- Scratch script (not committed): split `git show a5c8a4b:README.md` into paragraphs, table
  rows and list items outside fenced code. Skip the head block (lines 1–17), `## The
  one-paragraph pitch` and the doc-links line, since those were rewritten on purpose. For each
  remaining item of ≥ 40 characters, normalise whitespace and search for its first 40
  normalised characters across `docs/**/*.md`, `CONTRIBUTING.md`, `README.md`. Print the
  misses.
- For each miss, either find the reworded text (the clarity edits in phases 2–3 changed some
  wording) or restore the fact into the doc the strategy's section map names. Record "N items,
  M reworded, 0 lost" in the step report.
- Prepend `## Notes for future plans (from phase 4)` to
  `plans/public-release/phase-05-ops-docs-accuracy.md`, as phase 3
  did for phase 4. Use ≤ 8 bullets:
  - `just lint-docs` / `test_check_links.py` check links, anchors and alt text in every `*.md`
    outside `plans/complete/`;
  - `test_config_docs.py` makes `docs/CONFIGURATION.md` list every Settings field,
    `.env.example` key, worker `env.get` name and compose `${VAR}` exactly once;
  - `test_docs_structure.py` requires every `docs/**/*.md` to be in `docs/README.md` (add a new
    QUICKSTART there), caps the README at 14 000 bytes, and caps images at 200 KB;
  - the README's inline Quickstart (5 lines) must match whatever the proven quickstart says;
  - DEPLOY.md §1 gained "How the container serves the app"; its numbering still skips §10;
  - the User Guide's Docker-form password-reset command (`docker compose exec app python -c …`)
    has not been run against a real container; prove it in the clean-clone run;
  - `just screenshots` regenerates `docs/images/`.

## Tests
File: `backend/tests/test_docs_structure.py` (extended). No shared fixtures.

| Test | Setup | Expected |
|---|---|---|
| `test_readme_within_budget` | `README.md` bytes | `<= README_MAX_BYTES` (message prints the size) |
| `test_readme_has_no_stale_phrases` | README text | none of `STALE_README_PHRASES` present |
| `test_readme_links_docs_index_and_policies` | `links()` targets in README | include `docs/README.md`, `LICENSE`, `CONTRIBUTING.md`, `SECURITY.md`, `docs/USER-GUIDE.md`, `docs/ops/DEPLOY.md` |
| `test_readme_names_source_url_setting` | README text | contains `EVERTOLD_SOURCE_URL` (phase-3 requirement) |
| `test_docs_index_lists_every_doc` | every `docs/**/*.md` except `docs/README.md` and `docs/archive/**` | each is a link target in `docs/README.md` (resolved relative to `docs/`) |
| `test_docs_index_entries_exist` | covered by `test_repository_markdown_has_no_broken_links` | `[]` |
| (phase 4) image tests | unchanged | green; README images are referenced, so they are not orphans |

## Verification
- `cd backend && uv run pytest tests/test_docs_structure.py tests/test_check_links.py tests/test_config_docs.py -q` while iterating.
- `just lint-docs` → `0 broken links`.
- `just check-fast` once at the end.
- `wc -c README.md` → ≤ 12 288 is the goal (the test only enforces 14 000).
- Render check: `gh extension list | grep -i markdown-preview` — if installed,
  `gh markdown-preview README.md`, else leave it to the human (push a branch, view on GitHub).
  Look for: badges, images side by side, the docs map links working.
- Manual read-through checklist (human, before committing):
  1. In the first screen of the rendered README, a stranger can say what it is, who it's for,
     what it costs, what they need, and where to click next.
  2. No feature is claimed that the app lacks; voice and photos are present.
  3. Every link in § Documentation opens the right doc.
  4. `docs/README.md` clearly marks the internal records.
  5. Step 6's report shows 0 lost items.
