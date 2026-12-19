# Release strategy — Evertold goes public

Take the private `TheGeneCode/EverTold` repo to a public, AGPL-3.0, self-hostable open-source
project without leaking anything personal, without shipping an unsafe default to strangers,
and with docs a stranger can follow from `git clone` to a running instance.

Three goals, in the order they are enforced:

1. **Privacy & security.** Nothing personal or infrastructure-identifying in the tree *or* the
   history; the app is safe-by-default for someone who is not the author.
2. **Must-haves for a public project.** Licence, security policy, contribution path, and the
   one product must-have the licence itself creates (AGPL §13 source offer).
3. **Public docs once-over.** README and `docs/` up to date, correct, and as clear as they can be
   for a stranger — not for "future-you".

## Pre-audit findings (2026-12-17, from the planning session)

These seeded the phases below. Each phase re-verifies its own rows before acting.

| # | Finding | Where | Severity | Phase |
|--:|---|---|---|---|
| F1 | Personal author email on 169 of 287 commits | git history (author/committer) | Privacy | 6 |
| F2 | A private LAN IPv4 hard-coded as default NAS host | `.env.example:278`, `scripts/nas-deploy.ps1:35`, `scripts/nas-checkpoint.ps1:36`, `scripts/sync-env-to-nas.ps1:24`, `ops/nas-canonical/*`, two `plans/complete/` files | Infra id | 1 (tree), 6 (history) |
| F3 | Synology volume layout (`/volume1/...` paths) | `.env.example:267,286`, `docs/ops/DEPLOY.md`, `docs/ops/UPDATE.md`, `justfile:385`, 82 files total | Infra id (low) | 1, 5 |
| F4 | Name of a private sibling repo (+ its paths and env-var prefix) | `ops/nas-canonical/` (vendored snapshot + `.baseline.diff`s), `backend/tests/test_nas_canonical_drift.py`, commit messages | Privacy | 1 (tree), 6 (history) |
| F5 | Two curl cookie jars, deleted but still in history (`backend/cookies.txt`, `jar`) — localhost dev session tokens, expired Aug/Sep 2026 | git history | Low (dead dev tokens) | 6 |
| F6 | gitleaks over full history: 4 hits, all test fixtures (hard-coded `token_hash` keyword arguments) | `backend/tests/test_checkpoint_store.py`, `backend/tests/test_ops_deploy_scripts.py` | False positive → allowlist | 1 |
| F7 | `.claude` is gitignored but `.claude/CLAUDE.md` is tracked; `plans/` (239 files) and `docs/plan-notes.md` are internal build history | repo root | Decide what ships | 1 |
| F8 | No `LICENSE`, `SECURITY.md` (root), `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, issue/PR templates; `frontend/package.json` `"private": true`, no licence fields | repo root, manifests | Must-have | 3 |
| F9 | No in-app source link / About screen — AGPL-3.0 §13 requires offering source to network users | `frontend/src` | Must-have (licence) | 3 |
| F10 | `README.md` is 90 KB; says "Working title", "Status: scaffolding in progress", v1 scope "no voice/photos" (both shipped); links `plans/mvp/` (moved to `plans/complete/mvp/`) | `README.md:6,15-17,26-49`; also `docs/UX-AUDIT.md` | Docs | 4 |
| F11 | Ops runbooks are written for one NAS and "future-you" | `docs/ops/*.md` | Docs | 5 |
| F12 | No screenshots anywhere in the repo | — | Docs | 4 |
| F13 | GitHub keeps `refs/pull/*` for every past PR (13 Dependabot commits ⇒ PRs exist); a force-push to the *same* repo leaves the old, unscrubbed commits fetchable by SHA once public | GitHub | Privacy | 6 |
| ✓ | CI workflows: least-privilege `permissions:`, `dependabot-auto-merge.yml` guards on actor + `head_repository` (fork-safe under `workflow_run`) | `.github/workflows/` | OK — re-verify only | 2 |
| ✓ | `.gitignore` covers `.env*`, `data/`, `*.db*`, `.demo/`, cookie jars; demo personas use `@demo.test` / `555-01xx` | — | OK | — |

## Locked-in decisions

- **Licence: AGPL-3.0-or-later.** A self-hosted web app: anyone who runs a modified copy as a
  service must share their changes, so no one can close it into a paid StoryWorth-style clone.
  Consequence: the running app must link to its source (F9).
- **History: rewrite with `git filter-repo`, publish to a *fresh* GitHub repo.** Rewrite author
  email → GitHub noreply, scrub F2/F3/F4 strings via an **untracked** replace-text file, drop the
  F5 files. Push the result to a new repo; the old private repo is renamed/archived and stays
  private (F13). Never force-push the rewrite over the existing repo.
- **The denylist of private strings is never committed.** It lives in an untracked local file
  (`.publish-denylist`, gitignored) — committing it would publish exactly what it guards. CI gets
  gitleaks instead.
- **Destructive and outward-facing steps are the human's.** Phase 6's plan writes scripts and a
  checklist; creating the repo, pushing, flipping visibility and re-pointing the NAS are run by
  the human, one gate at a time.
- **Memories-are-sacred still binds.** Nothing in this release touches data paths beyond
  adding an About screen; the NAS instance keeps running throughout, and its remote is
  re-pointed only after the new repo is verified.

## How to use these prompts

Each `phase-NN-*.md` holds one high-level prompt to paste into `/plan-feature`, which explores,
asks, and writes an implementation plan; then run `/implement-plan` on it. Build **in order** —
phase 6 rewrites history, so every tree change must land before it. When a phase completes,
prepend a short "Notes for future plans" section to the *next* phase file (entry points,
gotchas) so each planning session starts oriented.

## Phase order & dependencies

| Phase | File | Builds on | Outcome |
|------:|------|-----------|---------|
| 1 | `phase-01-privacy-scrub-tree.md` | — | HEAD free of personal/infra identifiers; local denylist scanner; gitleaks in CI + pre-commit; decision on what internal folders ship ✓ |
| 2 | `phase-02-app-security-pass.md` | 1 | safe-by-default config for strangers; security review of auth/tokens/uploads/import; dependency audit; threat-model section; GitHub security settings checklist ✓ |
| 3 | `phase-03-oss-must-haves.md` | 1 | LICENSE + manifests, SECURITY/CONTRIBUTING/CoC, templates, in-app About + source link (AGPL §13), version + CHANGELOG |
| 4 | `phase-04-readme-docs-restructure.md` | 3 | README rewritten for strangers (≤ ~12 KB); reference material moved into `docs/`; screenshots; docs index; no stale/broken links ✓ |
| 5 | `phase-05-ops-docs-accuracy.md` | 4 | ops runbooks generalised beyond one NAS; quickstart proven on a clean machine; link + env-var accuracy guards ✓ |
| 6 | `phase-06-history-rewrite-go-public.md` | 1–5 | rewritten history verified clean; new public repo; GitHub settings on; NAS re-pointed; v1.0.0 tagged. **Go-public milestone** ✓ |

Phases 2 and 3 both build only on 1 and can swap. Phase 6 is strictly last.

## Definition of done (overall)

- `gitleaks git` over the **rewritten** history: 0 findings (fixtures allowlisted with a reason).
- `.publish-denylist` scan over the rewritten history (blobs, paths, commit messages,
  author/committer fields): 0 hits.
- A stranger following only `README.md` → linked quickstart reaches the first-run setup screen
  on a clean machine with Docker, no NAS, no Cloudflare.
- `LICENSE` (AGPL-3.0), `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md` present; every
  screen can reach an About page with version + source link.
- GitHub: private vulnerability reporting, secret scanning + push protection, Dependabot alerts,
  branch protection on `main`, fork-PR workflows require approval.
- `just check-fast` green; `just check-full` green (human-run) before the visibility flip.
