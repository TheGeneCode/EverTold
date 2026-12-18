# Plan: A plain first install (DEPLOY.md)

## Phase Context
Phase 3 of 4 (index: `plans/publish-ready-docs/strategy-publish-ready-docs.md`).
- Phase 1 removed private-doc pointers.
- Phase 2 rewrote CHECKPOINTS.md and UPDATE.md, removed the maintainer voice from all
  runbooks, and added `test_runbooks_are_written_for_any_reader`. It also set the writing
  rules (phase 2 plan, § Approach, rules 1–5) that this phase follows.

This phase trims `docs/ops/DEPLOY.md` to the install path. It moves container internals and
design rationale into `docs/ARCHITECTURE.md`, and creates `docs/ops/OPS-CHECKS.md` for
contributor checks. Phase 4 extends that file.

Run after `publish-ready-docs-phase-02.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes
from its checkpoint.

## Context
DEPLOY.md is the first real page a new Steward reads. Its §1 runs about 50 lines into the
Vite-less SPA fallback, the multi-stage Dockerfile, git-sourced dependencies, Alembic and a
dev-shaped compose run on port 8081, before step 2 asks the reader to pick a folder. §13 is
a design-rationale essay (why no Cloudflare Access). §11, the non-Cloudflare route, sits in
the middle of the numbered path. The steps themselves (§2–§10) are already plain.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Writing rules 1–5 | `plans/publish-ready-docs/publish-ready-docs-phase-02.md` § Approach |
| Design home for deploy internals | `docs/ARCHITECTURE.md` § Deployment & ops (line ~629) |
| Runbook header + guard lists | `backend/tests/test_ops_docs_accuracy.py` (`RUNBOOKS`, `test_every_runbook_opens_with_who_needs_time`) |
| Docs index rule (every published `docs/**/*.md` linked from the index) | `backend/tests/test_docs_structure.py::test_docs_index_lists_every_doc`, `docs/README.md` |
| Inbound link to the section being removed | `docs/DEVELOPMENT.md:252` → `ops/DEPLOY.md#how-the-container-serves-the-app` |
| Recipes named in moved text | `justfile` `smoke`, `compose-check`, `check-ops`, `prod-profile-check` |

## Approach
DEPLOY keeps §2–§10 almost as they are. §1 shrinks to what the reader is building
(diagram, no port-forwarding, the four containers in one plain sentence each). Internals go
to ARCHITECTURE, which is where a contributor looks for them. The dev-shaped compose run and
smoke test go to the new OPS-CHECKS.md, which is for contributors and people changing the
deploy files. The non-Cloudflare route and the Synology notes become labelled sections after
Troubleshooting. §13's rationale merges into ARCHITECTURE's existing one-line bullet on
Cloudflare Access.

Rejected: a new "HOW-IT-WORKS.md" for internals. ARCHITECTURE § Deployment & ops already is
that page, and a second one would drift.

## Implementation Steps
**Model profile:** 0 opus · 4 sonnet · 0 haiku

### Step 1 — Create `docs/ops/OPS-CHECKS.md`
**Model:** sonnet — new doc assembled from moved text
```
# Checking changes to the deploy and backup files
**Who this is for:** contributors, and anyone changing `docker-compose*.yml`, `Dockerfile`, `ops/` or `scripts/`.
**You need:** a dev checkout with Docker; some checks need the production stack on a real server.
**Time:** 5 minutes for the smoke test; longer for the full set.

<1 sentence: running Evertold for a family never needs this page; DEPLOY.md and UPDATE.md do.>

## Quick local run of the container
  DEPLOY §1's "For quick local testing" block (cp .env.example / docker compose up -d --build /
  curl :8081) and its `bash scripts/compose-smoke.sh` / `just smoke` paragraph, verbatim.

## Before a change to the production compose file
  `just compose-check`, `just prod-profile-check` (one line each, what they prove), and
  `just check-ops` (what it runs, and that only a create on the real host proves the host
  accepts the container settings).
```
Phase 4 appends the backup-engine and restore-drill checklists. Do not add placeholder
headings for them. In `docs/ops/UPDATE.md` § A full ops check on your server (from phase 2),
add one sentence: "What each check covers: `[OPS-CHECKS.md](OPS-CHECKS.md)`." Add the new
file to:
- `docs/README.md` under **Contributing**, after `ops/CHECKPOINTS.md`:
  `- [ops/OPS-CHECKS.md](ops/OPS-CHECKS.md) — checks to run when changing the deploy and backup files.`
- `RUNBOOKS` in `backend/tests/test_ops_docs_accuracy.py` (add `"OPS-CHECKS.md"` to the
  name tuple). It then gets the header, accuracy and voice guards.

### Step 2 — Move internals into `docs/ARCHITECTURE.md` § Deployment & ops
**Model:** sonnet — merge without duplicating existing bullets
Add two bullets after the first bullet of § Deployment & ops:
- **One container serves everything.** FastAPI serves the built SPA from
  `EVERTOLD_STATIC_DIR` with an `index.html` fallback for client-side routes; `/api/*`
  always wins, so unknown API paths stay JSON 404s. The multi-stage `Dockerfile` builds
  the SPA on Node and the backend venv in a builder stage (the only stage with `git`, for
  git-sourced dependencies), then copies both into a `uv`-managed Python image. The
  entrypoint runs the gated migration, then uvicorn.
- Extend the existing "No Cloudflare Access on family-facing paths" bullet with DEPLOY §13's
  reasoning, in two sentences:
  - A second login on an elder's rarely touched device breaks the no-session-expiry rule
    (`docs/UX-PRINCIPLES.md` §15).
  - Access on `/admin` only stays an option, because the Steward already types a password
    there.

Update `docs/DEVELOPMENT.md:252`'s link to `ARCHITECTURE.md#deployment--ops`. Confirm the
slug with `scripts/check_links.py::github_slug`.

### Step 3 — Trim and reorder `docs/ops/DEPLOY.md`
**Model:** sonnet — existing text, moved; new text only where given
New section order and content:
1. Header + intro paragraph: unchanged.
2. `## 1. What you're building`:
   - Keep the first paragraph, the diagram and the "nothing to port-forward" paragraph.
   - Replace everything from `### How the container serves the app` to the end of §1 with:
     > The production stack runs four containers: `app` (Evertold itself), `cloudflared`
     > (the tunnel), `litestream` (keeps a live copy of the database on a second disk) and
     > `backup` (a nightly encrypted copy somewhere else). Voice transcription is optional:
     > `[TRANSCRIPTION.md](TRANSCRIPTION.md)`. Every setting is in
     > `[CONFIGURATION.md](../CONFIGURATION.md#deploy-and-compose)`.
   - Add one breakout:
     `> **Curious how it fits together?** [ARCHITECTURE.md § Deployment & ops](../ARCHITECTURE.md#deployment--ops).`
3. §2–§4: unchanged.
4. §5: turn the "**Why `app:8000` and not `localhost:8000`**" paragraph into a blockquote
   breakout: `> **Why `app:8000`, not `localhost:8000`:** …`. Same text.
5. §6–§10: unchanged.
6. `## 11. Troubleshooting`: old §12, unchanged.
7. `## If you'd rather not use Cloudflare`: old §11 text, unchanged except the first
   sentence, which starts "You can put Caddy, …". Unnumbered, because it is a breakout.
8. `## On a Synology NAS` and `### Synology troubleshooting`: as phase 2 left them.
9. Delete old §13 (now in ARCHITECTURE).

Then `git grep -n 'DEPLOY.md' -- docs README.md CONTRIBUTING.md SECURITY.md backend/tests scripts`
and fix any prose that cites a DEPLOY section number that moved (old §11–§13). Known
`#anchor` links are caught by `check_links`.

### Step 4 — Quick consistency pass
**Model:** sonnet — read-through against the rules
Read DEPLOY.md top to bottom against the phase 2 writing rules. Two fixes only:
- An aside longer than three lines in §2–§10 becomes a labelled blockquote.
- Jargon a first-time Steward would trip on gets a plain gloss on first use (e.g.
  "compose" → "Docker Compose (the tool that starts the containers together)").

Do not change commands. List any change beyond those two kinds in the step report instead of
making it.

## Tests
No new test functions. The guards encode this phase:

| Test | Setup | Expected |
|---|---|---|
| `test_every_runbook_opens_with_who_needs_time` | `RUNBOOKS` now includes `OPS-CHECKS.md` | passes |
| `test_docs_index_lists_every_doc` | new `docs/ops/OPS-CHECKS.md` | passes (index entry added) |
| `test_every_just_recipe_named_in_docs_exists` / `…repo_path…` / `…env_var…` | moved text in OPS-CHECKS, ARCHITECTURE, DEPLOY | passes |
| `test_synology_specifics_live_only_in_labelled_sections` | DEPLOY reordered | passes |
| `test_runbooks_are_written_for_any_reader` | OPS-CHECKS added to `RUNBOOKS` | passes |
| `backend/tests/test_check_links.py` | removed anchor `#how-the-container-serves-the-app` | passes after the DEVELOPMENT.md link fix |

## Verification
- `just check-fast` — lint + unit tests, both stacks (doc guards, links and anchors).
- `just privacy-scan` → `0 hits`.
- `wc -l docs/ops/DEPLOY.md` is at least 40 lines shorter than before. `git grep -n
  'genekit\|Vite\|Alembic' -- docs/ops/DEPLOY.md` prints nothing.
- Read DEPLOY.md as a first-time Steward: §1 fits on one screen, and the numbered steps run
  without a detour.
