# Strategy: README for strangers + reference docs in `docs/`
**Verify:** `just check-fast`
**Queue:** not fit (the Verify gate cannot judge prose clarity, screenshot content or the GitHub render — each phase ends with a human read-through); run each phase with /implement-plan

Source prompt: `plans/public-release/phase-04-readme-docs-restructure.md` (findings F10, F12 in
`plans/public-release/README.md`).

## Overview

`README.md` is 89.6 KB and holds a pitch, a stale status, the dev manual, the config table, the
whole REST reference and screen-by-screen UX notes. This strategy splits it into a short
README for a stranger (a would-be Steward first, a would-be contributor second), plus
`docs/CONFIGURATION.md`, `docs/API.md`, `docs/DEVELOPMENT.md`, `docs/USER-GUIDE.md` and an
expanded `docs/ops/DEPLOY.md` §1. It adds screenshots and a `docs/README.md` index. Guards go
in **first**, so every later move is checked as it lands: a stdlib link + anchor checker and a
config-doc coverage test. All the moved text is sliced out by a scratch script, never retyped,
so nothing is lost and no output tokens are spent copying 80 KB. Phased because the moves, the
two prose rewrites (User Guide, README) and the screenshot tooling are each a full session of
work.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Dev manual home | New `docs/DEVELOPMENT.md`; `CONTRIBUTING.md` stays short and stays canonical for setup | CONTRIBUTING is 3.4 KB and phase 3 made it the setup source; the dev material is ~25 KB |
| Health check section | `docs/API.md` §Health (not CONFIGURATION as the prompt suggested) | It is an endpoint with a response contract; CONFIGURATION and DEPLOY link to it |
| "Locked-in decisions (v1)" table | Moved verbatim to `docs/ARCHITECTURE.md` § Product decisions (v1) | It is a design record, not stranger copy. A move, not an architecture rewrite, so it is in scope |
| "How the build works" | `docs/DEVELOPMENT.md` § How Evertold was built (history, pointing at `plans/complete/mvp/`) | Internal process; keep it findable, out of the README |
| Competitor pricing in the pitch | Drop the numbers; keep the comparison qualitative | Prices go stale and cannot be checked offline |
| Link checker | `scripts/check_links.py`, stdlib only, run by a pytest test (so `check-fast` and CI's `test-api` both gate it with no workflow change), plus `just lint-docs` for readable output | Same pattern as `scripts/privacy_scan.py` + `backend/tests/test_privacy_scan.py` |
| File set the checker scans | `git ls-files --cached --others --exclude-standard -- '*.md'` minus `plans/complete/` | Includes new untracked docs before they are staged; skips ignored dirs (`node_modules`, `.venv`) for free |
| Path case | Checked exactly, per path component | The dev box is Windows (case-insensitive); GitHub is not. A `docs/Api.md` link passes locally and 404s in public |
| Screenshots | Own Playwright config (`playwright.screenshots.config.ts`), demo seed as the webServer's first command, `*.shot.ts` suffix so neither the main suite nor Vitest picks it up | Mirrors `playwright.drill.config.ts`; fictional demo personas only |
| Screenshot size | iPhone 13 at `deviceScaleFactor: 2`, desktop 1280×800 at 1, viewport-only; ≤ 200 KB enforced by a test | Default iPhone DPR 3 gives ~1170×2532 PNGs well over budget |

## Architecture Overview

```
README.md                         ≤ ~12 KB stranger-facing (phase 5)
CONTRIBUTING.md                   setup (canonical) → links docs/DEVELOPMENT.md
docs/
  README.md                       index: one line per doc + who it is for (phase 5)
  USER-GUIDE.md                   plain language, for the Steward who teaches the elder (phase 3)
  CONFIGURATION.md                every EVERTOLD_* / worker / compose variable (phase 2)
  API.md                          REST reference + "no OpenAPI endpoint, here is how to dump it" (phase 2)
  DEVELOPMENT.md                  recipes, CI, demo, checkpoints, frontend shape, screen notes, build history (phase 3)
  ARCHITECTURE.md                 + § Product decisions (v1); § Milestones de-staled (phase 5)
  images/*.png                    4 screenshots (phase 4)
  ops/DEPLOY.md                   §1 gains "how the container serves the app" (phase 3)
scripts/check_links.py            (phase 1)
frontend/playwright.screenshots.config.ts, frontend/e2e/docs-screenshots.shot.ts   (phase 4)
backend/tests/test_check_links.py      (phase 1)
backend/tests/test_config_docs.py      (phase 2)
backend/tests/test_docs_structure.py   images (phase 4) + README size + index completeness (phase 5)
```

## README section → destination map (every heading lands somewhere)

Line numbers are from the README at commit `a5c8a4b`. The `#` lines inside code fences at 239,
241, 330, 331, 464, 467, 468, 548, 586, 590, 696, 852–854 are shell comments, not headings.

| README heading (line) | Destination | Phase |
|---|---|---|
| `# Evertold` + badges, "Working title", intro, **Status** (1–17) | New README head (rewritten; "Working title", "Status: scaffolding" and the `plans/mvp/` link deleted) | 5 |
| `## The one-paragraph pitch` (19) | README § Why (rewritten, no prices) | 5 |
| `## Locked-in decisions (v1)` (26) + doc-links line (44–49) | Table → `docs/ARCHITECTURE.md` § Product decisions (v1); links → `docs/README.md` | 5 |
| `## Development` (50) | `docs/DEVELOPMENT.md` § Day-to-day (prerequisites deduped → CONTRIBUTING § Development setup) | 3 |
| `### Task recipes` (76) + tier prose | `docs/DEVELOPMENT.md` § Task recipes, § Verification tiers | 3 |
| `### Continuous integration` (141), `#### Reproducing CI locally` (156) | `docs/DEVELOPMENT.md` § Continuous integration | 3 |
| `### Demo environment` (180) | `docs/DEVELOPMENT.md` § Demo environment | 3 |
| `### Test-state checkpoints` (231) | `docs/DEVELOPMENT.md` § Test-state checkpoints (→ `docs/ops/CHECKPOINTS.md`) | 3 |
| `### Configuration` (251) | `docs/CONFIGURATION.md` | 2 |
| `### Email` (301) | `docs/CONFIGURATION.md` § Email | 2 |
| `### Health check` (322) | `docs/API.md` § Health | 2 |
| `### Accounts and sessions` (341) | `docs/API.md` § Accounts and sessions; the password-reset floor command → `docs/USER-GUIDE.md` § Locked out (phase 3) | 2, 3 |
| `### Claim links` (407) | `docs/API.md` § Claim links | 2 |
| `### Steward admin API` (432) | `docs/API.md` § Steward admin | 2 |
| `### Journals and entries API` (482) | `docs/API.md` § Journals and entries | 2 |
| `### Attachments API` (559) | `docs/API.md` § Attachments | 2 |
| `### Sync API` (600), `### Sync on the client` (709) | `docs/API.md` § Sync (client behaviour as a subsection) | 2 |
| `### Search API` (730) | `docs/API.md` § Search | 2 |
| `### Export API` (803) | `docs/API.md` § Export | 2 |
| `### Import API` (857) | `docs/API.md` § Import | 2 |
| `### The print keepsake` (886) | `docs/USER-GUIDE.md` § Print a keepsake; implementation detail → `docs/DEVELOPMENT.md` § Screen notes | 3 |
| `### Installing it (PWA)` (896) | `docs/USER-GUIDE.md` § Put Evertold on the phone; detail → DEVELOPMENT § Screen notes | 3 |
| `### Frontend shape` (924) | `docs/DEVELOPMENT.md` § Frontend shape | 3 |
| `### Steward screens` (950), `### Journaler screens` (1006), `### Viewer screens` (1103) | `docs/USER-GUIDE.md` (rewritten for a non-developer); component/route/implementation detail kept verbatim in `docs/DEVELOPMENT.md` § Screen notes | 3 |
| `### Production shape` (1153) | `just serve-prod` part → `docs/DEVELOPMENT.md`; static-serving behaviour → `docs/ops/DEPLOY.md` §1 | 3 |
| `## Deploy` (1168) prose | `docs/ops/DEPLOY.md` §1 What you're building | 3 |
| `## Deploy` env table (1201–1210) | `docs/CONFIGURATION.md` § Deploy and compose | 2 |
| `## How the build works` (1214) | `docs/DEVELOPMENT.md` § How Evertold was built | 3 |

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `scripts/privacy_scan.py` + `backend/tests/test_privacy_scan.py:13-17` | Stdlib script under `scripts/` loaded in a backend test via `importlib.util.spec_from_file_location` (register in `sys.modules` before `exec_module`) |
| `backend/tests/test_env_example.py` | `REPO_ROOT = Path(__file__).resolve().parents[2]`; `.env.example` key regex `^([A-Z][A-Z0-9_]*)=(.*)$` |
| `backend/src/evertold/config.py:53-263` | `Settings.model_fields` (prefix `EVERTOLD_`), defaults, `Field(ge=…, le=…)` bounds, the comment above each field |
| `worker/transcriber/src/evertold_transcriber/config.py:60-112` | Worker env names read via `env.get("…")` |
| `frontend/playwright.drill.config.ts` + `frontend/e2e/instances.ts` (`makeInstance`, `backendCommand`, `backendEnv`) | Pattern for a separate one-instance Playwright config |
| `backend/src/evertold/demo_seed/__main__.py` (`--force --base-url --json`) + `report.py:48-74` | Seeds the fictional cast; the manifest has `steward.display_name/password`, `personas[].key/role/claim_url` |
| `backend/src/evertold/main.py:317` `create_app()` | `create_app().openapi()` still builds the schema (docs/redoc/openapi URLs are `None` in every mode) |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `readme-docs-restructure-phase-01.md` | Doc guards | `scripts/check_links.py`, its tests, `just lint-docs`, every link broken today fixed | — |
| 2 | `readme-docs-restructure-phase-02.md` | Reference docs | `docs/CONFIGURATION.md` (every variable), `docs/API.md`, `test_config_docs.py` | 1 |
| 3 | `readme-docs-restructure-phase-03.md` | Developer + user docs | `docs/DEVELOPMENT.md`, `docs/USER-GUIDE.md`, DEPLOY §1, the forgot-password copy re-pointed | 2 |
| 4 | `readme-docs-restructure-phase-04.md` | Screenshots | `just screenshots`, 4 PNGs in `docs/images/`, size/orphan guard | 1 (3 for the User Guide image links) |
| 5 | `readme-docs-restructure-phase-05.md` | README + index + clarity pass | New README ≤ ~12 KB, `docs/README.md`, ARCHITECTURE decisions/milestones, stale-reference sweep, phase-5 notes | 2, 3, 4 |

## Deferred / Out of Scope for v1

- Rewriting ops runbook content: author-specific paths, push-to-NAS scripts, quickstart proof
  (public-release phase 5). DEPLOY.md's numbering gap (§9 → §11) is left for phase 5.
- Architecture changes beyond the moved decisions table, the de-staled §Milestones and link fixes.
- Checking external URLs (the checker skips any target with a scheme).
- A password-reset CLI command (the User Guide documents the existing snippet).
- i18n of docs.

## End-to-End Verification

1. `just check-fast` green (includes the link checker, config-doc coverage and docs-structure tests).
2. `just lint-docs` prints `0 broken links`.
3. `just screenshots` regenerates the four PNGs with no diff in content (pixel noise is fine).
4. `README.md` ≤ 12 KB (`wc -c README.md`), first screen answers: what, who for, cost, what you
   need, where next.
5. Push to a branch and view the README on GitHub, or run `gh markdown-preview README.md` if
   that extension is installed: images render, badges render, every link in the docs map opens.
6. Mapping check: for every row of the map above, a distinctive sentence from the old section
   is found in its destination (phase 5 Step 6 scripts this against `git show a5c8a4b:README.md`).
