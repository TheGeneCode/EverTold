# Strategy: Open-source must-haves (AGPL licence, source offer, policies, version)
**Verify:** `just check-fast`

## Overview
Phase 3 of the public-release track (`plans/public-release/README.md`, findings F8, F9). The repo
gains everything a public AGPL-3.0 project needs before strangers arrive: the verbatim licence and
manifest licence fields, an in-app **About Evertold** screen that makes the AGPL §13 source offer
from every role's shell, one source of truth for the app version, a private vulnerability-report
path, a contribution path, a code of conduct, issue/PR templates and a changelog. Split into two
phases for **session-sizing** and layer separation: phase 1 is the product change (backend setting
+ endpoint, frontend screen + navigation, tests); phase 2 is repository documents only. Each fits
one `/implement-plan` session.

## Stack Decisions
| Concern | Choice | Why |
|---|---|---|
| Where the source URL is served | New public `GET /api/about` (no DB, no auth) | `/api/health` is the ops probe and touches SQLite; `/api/features` needs a session. About must work signed-out (AGPL §13 covers every network user) |
| Source URL setting | `EVERTOLD_SOURCE_URL`, default `https://github.com/TheGeneCode/EverTold`, absolute http(s) or boot is refused | A modified fork must point at *its* source; a blank value must not silently remove the offer |
| Route for the screen | `/about-evertold`, top-level (outside every route group), in `PUBLIC_PATHS` | `/about` is already the Journaler's "About you" facts screen (`routes/(journaler)/about`); one route reachable from all three shells and signed-out |
| Entry points | Settings sheet (Journaler + Viewer shells), admin header nav (Steward), `/login` footer link | No new bottom tab (UX-PRINCIPLES §2); same pattern as "About you" / Trash in `SettingsSheet.svelte` |
| Version source of truth | `backend/src/evertold/__init__.py::__version__`; `backend/pyproject.toml` reads it via `[tool.hatch.version]` (`dynamic = ["version"]`); bumped to `1.0.0` now | Removes the 0.1.0 duplicate; uv.lock stops recording the root version, so a release bump never needs a relock. `frontend/package.json` version is informational, pinned equal by a test |
| Worker version | `evertold-transcriber` stays independently versioned (`0.1.0`) | Separate image speaking a documented HTTP contract |
| SPDX headers | None | Root `LICENSE` + manifest fields suffice; headers are churn |
| `license-files` in pyproject | Omitted | PEP 639 forbids `..` paths and `LICENSE` lives at repo root, outside `backend/`; wheels are never published |
| `docs/ops/SECURITY.md` | Renamed `docs/ops/HARDENING.md` | Two files named SECURITY confuse; root file is the policy, HARDENING is the engineering record |
| Reporting channel | GitHub private vulnerability reporting only; no email anywhere | Same policy as genekit's `SECURITY.md`; personal email is a privacy finding (F1) |

## Architecture Overview
```
LICENSE                                   (phase 1, verbatim AGPL-3.0 from gnu.org)
SECURITY.md  CONTRIBUTING.md  CODE_OF_CONDUCT.md  CHANGELOG.md  [THIRD_PARTY_NOTICES.md]  (phase 2)
.github/ISSUE_TEMPLATE/{bug_report.yml,feature_request.yml,config.yml}  (phase 2)
.github/pull_request_template.md          (phase 2)
docs/ops/HARDENING.md                     (phase 2, renamed from docs/ops/SECURITY.md)
backend/
  pyproject.toml                          license + dynamic version
  src/evertold/__init__.py                __version__ = "1.0.0"
  src/evertold/config.py                  source_url setting + shared URL validator
  src/evertold/api/about.py               NEW  GET /api/about
  src/evertold/api/__init__.py            include about router
  tests/test_about.py                     NEW
  tests/test_release_metadata.py          NEW  versions agree, licence fields, LICENSE header
  tests/test_repo_policy_docs.py          NEW  (phase 2)
worker/transcriber/pyproject.toml         license field
frontend/
  package.json                            version 1.0.0 + license
  src/lib/about.ts  about.test.ts         NEW  fetch + describe with fallback
  src/lib/strings.ts                      titles.aboutEvertold + about block
  src/lib/session.ts                      PUBLIC_PATHS += '/about-evertold'
  src/routes/about-evertold/+page.svelte  NEW
  src/lib/components/SettingsSheet.svelte link
  src/routes/admin/+layout.svelte         nav link
  src/routes/login/+page.svelte           footer link
  e2e/screens.ts  e2e/shell-guard.spec.ts registry entry + role tests
```

## Infrastructure to Reuse
| Source | What to reuse |
|---|---|
| `backend/src/evertold/api/health.py` | Router + inline response model shape for `api/about.py` |
| `backend/src/evertold/config.py:352-362` `_public_base_url_is_absolute_http` | Generalise to validate `source_url` too |
| `backend/tests/test_health.py:37-55` | `monkeypatch.setenv` + `get_settings.cache_clear()` + `create_app()` override pattern |
| `backend/tests/test_env_example.py` | Repo-file hygiene test style (`REPO_ROOT`) |
| `frontend/src/lib/health.ts` + `health.test.ts` | Injectable-`fetchFn` loader + pure describe function |
| `frontend/src/routes/needs-link/+page.svelte` | Standalone public page layout |
| `SettingsSheet.svelte` "About you"/Trash sections | Link-row markup |
| `../genekit/SECURITY.md`, `../genekit/CONTRIBUTING.md` | Tone and structure of the policy files (genekit is MIT — compatible with AGPL) |

## Phase Breakdown
| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `oss-must-haves-phase-01.md` | Licence, version, About screen | `LICENSE`, manifest licence fields, single-source `1.0.0`, `EVERTOLD_SOURCE_URL`, `/api/about`, About screen reachable from all roles + signed-out | public-release phase 1 |
| 2 | `oss-must-haves-phase-02.md` | Repository policy documents | HARDENING rename, `SECURITY.md`, `CODE_OF_CONDUCT.md`, `CONTRIBUTING.md`, templates, `CHANGELOG.md`, third-party audit, policy-doc guard test, notes for public-release phase 4 | phase 1 |

## Deferred / Out of Scope for v1
- Publishing a container image (public-release phase 6 decides).
- Docs restructure / README rewrite (phase 4 — it links to `CONTRIBUTING.md` instead of duplicating dev setup).
- Translations of the About copy.
- An About link on `/needs-link` and `/setup` (signed-out users can still reach `/about-evertold`; `/login` carries the link).
- Splitting `frontend/src/lib/strings.ts` (already ~1200 lines) — pre-existing; candidate for BACKLOG, not this feature.
- Dating the `1.0.0` CHANGELOG entry and tagging — phase 6.

## End-to-End Verification
1. `just check-fast` green after each phase.
2. Phase 1: `just check-e2e-smoke shell-guard titles` and `just test-matrix-fast` green.
3. Manual: `just dev-api` + `just dev-web`, sign in as each role, open Settings (Journaler/Viewer) or the admin header (Steward) → **About Evertold** shows `Version 1.0.0` and a source link to `https://github.com/TheGeneCode/EverTold`; signed out, `/login` → About link works. With `EVERTOLD_SOURCE_URL=https://example.org/fork` the link follows it.
4. Phase 2: every root policy file renders on GitHub preview; `git grep "ops/SECURITY.md" -- . ':!plans/complete' ':!docs/archive'` returns nothing.
