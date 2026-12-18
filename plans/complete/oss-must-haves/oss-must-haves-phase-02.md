## Phase Context
Phase 2 of 2. Strategy: `plans/oss-must-haves/strategy-oss-must-haves.md`. Phase 1 established
the root `LICENSE` (verbatim AGPL-3.0), AGPL licence fields in all three manifests, the single
app version `1.0.0` (`backend/src/evertold/__init__.py`), `EVERTOLD_SOURCE_URL` + public
`GET /api/about`, and the **About Evertold** screen at `/about-evertold` (Settings sheet, admin
header, login). This phase adds the repository policy documents only — no application code.
Run after `oss-must-haves-phase-01.md` is complete and green. Sized for one `/implement-plan`
session; if interrupted, re-run `/implement-plan <this file>` — it resumes from its checkpoint.

# Plan: Repository policy documents

## Context
Strangers arriving at a public repo look for a security policy, a contribution path, a code of
conduct, issue templates and a changelog. None exist (finding F8). The engineering record
`docs/ops/SECURITY.md` would collide by name with the root policy file, so it is renamed.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Engineering security record (to rename) | `docs/ops/SECURITY.md` — § Threat model (line 8), § What a stranger can learn (225) |
| Tone/shape precedent for policy files | `../genekit/SECURITY.md`, `../genekit/CONTRIBUTING.md` |
| Dev setup to lift | `README.md` § Development (line 50 onward — read only that section) |
| Verification tiers + what CI runs | `justfile` recipes `check-fast` (line 480), `check-e2e-smoke`, `check-full`; `.github/workflows/ci.yml` job names `Backend (lint + tests)`, `Frontend (lint + typecheck + unit + build)`, `Secret scan (gitleaks, full history)`; nightly `.github/workflows/e2e.yml` |
| Invariants a PR must not break | `.claude/CLAUDE.md` § Safety invariants, § Elder-first UX invariants; `docs/UX-PRINCIPLES.md` |
| Ideas backlog | `docs/FUTURE-IDEAS.md`, `docs/BACKLOG.md` |
| Shipped capability for the changelog | folder names in `plans/complete/` and `plans/complete/mvp/` (list with `ls`, do not open the plans); `docs/archive/BACKLOG-2026.md` headings only (`grep -n '^#'`) |
| Repo-file test style | `backend/tests/test_env_example.py`, `backend/tests/test_release_metadata.py` (phase 1) |
| Next public-release phase (handoff notes) | `plans/public-release/phase-04-readme-docs-restructure.md` |

Fixed values used below: repo `https://github.com/TheGeneCode/EverTold`; private report URL
`https://github.com/TheGeneCode/EverTold/security/advisories/new`. **No email address appears in
any file this phase writes** (privacy finding F1).

## Approach
Write each policy file once, short, and point at the engineering docs rather than restating them
(the root `SECURITY.md` links the threat model; `CONTRIBUTING.md` links the justfile tiers and
`.claude/CLAUDE.md`). Rename `docs/ops/SECURITY.md` → `docs/ops/HARDENING.md` first so every new
file links the final name. Verbatim third-party texts (Contributor Covenant) are fetched, never
retyped. A small pytest guard pins the properties that would silently regress: no email addresses,
the private-report link present, no live link to the old filename.

## Implementation Steps
**Model profile:** 0 opus · 7 sonnet · 1 haiku

### Step 1 — Rename the engineering record to HARDENING.md
**Model:** sonnet — mechanical rename with a grep check.
- `git mv docs/ops/SECURITY.md docs/ops/HARDENING.md`; retitle line 1
  `# Hardening: threat model, edge, and trust boundaries`; add one line under it:
  "The vulnerability-reporting policy is the root [SECURITY.md](../../SECURITY.md); this file is
  the engineering record behind it."
- Update every live reference: `git grep -l "ops/SECURITY.md" -- . ':!plans/complete' ':!docs/archive'`
  (known today: `.env.example`, `README.md`, `backend/src/evertold/auth/links.py`,
  `auth/ratelimit.py`, `config.py`, `middleware/security_headers.py`,
  `backend/tests/test_security_headers.py`, `docker-compose.prod.yml`, `docs/ARCHITECTURE.md`,
  `plans/public-release/*.md`, `plans/oss-must-haves/*.md`) → `ops/HARDENING.md`. Also the
  relative link in `docs/ops/DEPLOY.md:103` (`[SECURITY.md § First-run setup](SECURITY.md#first-run-setup)`
  → `[HARDENING.md § First-run setup](HARDENING.md#first-run-setup)`) and any other `](SECURITY.md`
  inside `docs/ops/`. Leave `plans/complete/` and `docs/archive/` untouched — they are historical records.
- Check: `git grep -n "ops/SECURITY.md\|](SECURITY.md" -- . ':!plans/complete' ':!docs/archive'` returns nothing.

### Step 2 — Root `SECURITY.md`
**Model:** sonnet — short policy text from a precise spec.
`SECURITY.md`, sections:
1. `# Security policy` — one line: Evertold holds families' private memories, so reports are taken seriously.
2. `## Supported versions` — only the latest release (`vX.Y.Z` tags) receives fixes; `main` is a
   working branch; no backports. Version is on the About Evertold screen and at `/api/about`.
3. `## Reporting a vulnerability` — GitHub private vulnerability reporting only: **Security →
   Report a vulnerability**, i.e. the advisories/new URL above. No public issue, no email —
   deliberately. Do not include real journal content, claim/invite links, session cookies or
   tokens; describe them instead.
4. `## What to include` — bullets: affected version, deployment shape (Docker on a NAS/VPS, behind
   Cloudflare Tunnel / another reverse proxy / direct), `EVERTOLD_TRUSTED_PROXY` mode, the role
   involved (Steward/Journaler/Viewer/signed-out), reproduction steps, impact.
5. `## What to expect` — best-effort: single maintainer, hobby project, no SLA; aim to acknowledge
   within two weeks; fix in a release and a GitHub advisory crediting the reporter unless they
   prefer otherwise. Coordinated disclosure: please give a fix a chance before publishing.
6. `## Scope` — link `docs/ops/HARDENING.md#threat-model` for actors, trust boundaries and what is
   explicitly out of scope (host compromise, a malicious Steward, …) rather than restating it;
   also § Accepted advisories / § What is deliberately not done.

### Step 3 — `CODE_OF_CONDUCT.md`
**Model:** sonnet — fetch verbatim, one placeholder substitution.
- Fetch Contributor Covenant 2.1 markdown verbatim (try in order, first 200 wins):
  `https://www.contributor-covenant.org/version/2/1/code_of_conduct/code_of_conduct.md`,
  `https://raw.githubusercontent.com/EthicalSource/contributor_covenant/release/content/version/2/1/code_of_conduct.md`.
  Strip only front-matter/Hugo shortcodes if the source has them; do not retype or abridge
  (`../genekit/CODE_OF_CONDUCT.md` is abridged — not a source).
- Replace the `[INSERT CONTACT METHOD]` placeholder with: "privately to the maintainer through
  GitHub — open a private report at https://github.com/TheGeneCode/EverTold/security/advisories/new
  and start the title with "Conduct:" — or use GitHub's *Report content* option on the comment or
  issue". No email.
- Check the attribution section still names version 2.1 and links contributor-covenant.org.

### Step 4 — `CONTRIBUTING.md`
**Model:** sonnet — synthesis from named sources; keep ≤ ~8 KB.
Sections:
1. **Who Evertold is for** — families recording an elder's memories; self-hosted; the elder-first
   rules in `docs/UX-PRINCIPLES.md` beat developer convenience. Fits: bug fixes, accessibility,
   docs, self-hosting improvements, items in `docs/BACKLOG.md`. For new features read
   `docs/FUTURE-IDEAS.md` first and open a feature-request issue before writing code.
2. **Development setup** — fewest commands, lifted from README § Development (prereqs: Python 3.13
   + `uv`, Node (version per `frontend/package.json` `engines`/`.nvmrc` if present), `just`, Docker
   optional), then `just dev-api` + `just dev-web`. README phase 4 will link here instead of
   duplicating — write it as the canonical copy.
3. **Before you open a PR** — run `just check-fast` (lint at 0 warnings + unit tests, both stacks
   + worker); for UI changes also `just check-e2e-smoke <spec>`; `just check-full` is the full
   pre-push gate (~25 min). CI runs the three jobs named above on every push; e2e runs nightly.
   Point to the `justfile` recipe comments and `docs/TEST-PERFORMANCE.md` for rationale.
4. **Vocabulary** — use `GLOSSARY.md` terms exactly (Journaler, Viewer, Steward, Prompt, Entry…)
   in code, docs and commits.
5. **Invariants a PR must not break** — memories are sacred (no hard deletes; soft delete + 30-day
   trash; sync never destructively overwrites an entry body — conflicts become copies; an unsynced
   draft is never silently lost); server DB is the source of truth; migrations reversible or back
   up first; tokens hashed, single-use, revocable; export always works; no external cloud
   dependencies, analytics, trackers or CDN assets; all copy in `frontend/src/lib/strings.ts`.
6. **Commits** — Conventional Commits as in `git log` (`feat(scope): …`, `fix(…)`, `docs(…)`,
   `chore(deps)`, `ci:`), imperative mood, one logical change per commit.
7. **AI-assisted contributions** — welcome; the conventions agents follow live in `.claude/CLAUDE.md`
   (and are a concise statement of the project rules for humans too). You are responsible for
   what you submit.
8. **Security** — never in a public issue; see `SECURITY.md`.
9. **Licence of contributions** — inbound = outbound: contributions are accepted under
   AGPL-3.0-or-later (the project's `LICENSE`); no CLA; you confirm you have the right to submit.

### Step 5 — Issue and PR templates
**Model:** haiku — fully specified YAML/markdown, caught by GitHub's form schema and the step-8 test.
- `.github/ISSUE_TEMPLATE/bug_report.yml` (issue form): `name: Bug report`, `labels: [bug]`,
  `body:` — markdown notice "**Do not paste journal content, names of family members, claim or
  invite links, cookies or tokens.** Describe them instead. Security problems: use private
  reporting (see SECURITY.md)."; `input` `version` (required; "From the About Evertold screen,
  e.g. 1.0.0"); `dropdown` `role` (Steward / Journaler / Viewer / Signed out; required);
  `input` `device` (device + OS, required); `input` `browser` (browser + version, installed as an
  app or not; required); `dropdown` `deployment` (Docker on NAS / Docker on VPS / bare metal /
  other); `textarea` `steps` (required); `textarea` `expected`; `textarea` `actual` (required);
  `textarea` `logs` with `render: text` and the description "Redact names, URLs and tokens".
- `.github/ISSUE_TEMPLATE/feature_request.yml`: `name: Feature request`, `labels: [enhancement]`;
  markdown "Please read docs/FUTURE-IDEAS.md first — your idea may already be there, with
  reasoning."; `checkboxes` "I checked FUTURE-IDEAS.md" (required); `textarea` `problem`
  (who is helped — elder, family reader, Steward — required); `textarea` `idea`; `textarea`
  `elder_impact` ("How would an elder experience this? See docs/UX-PRINCIPLES.md").
- `.github/ISSUE_TEMPLATE/config.yml`: `blank_issues_enabled: false`; `contact_links`:
  "Report a security vulnerability" → advisories/new URL, about "Privately — never in a public issue".
- `.github/pull_request_template.md`: What / Why (linked issue); checklist: `just check-fast`
  green; e2e smoke run for UI changes (name the specs); GLOSSARY terms used; copy added to
  `strings.ts`; no memories-are-sacred invariant touched (or explained); `.env.example` + docs
  updated for new settings; no personal data, tokens or journal content in the diff or screenshots.

### Step 6 — `CHANGELOG.md` and handoff notes
**Model:** sonnet — summarisation judgment.
- `CHANGELOG.md`, Keep a Changelog 1.1.0 header (link
  keepachangelog.com and semver.org), `## [Unreleased]` (empty), then
  `## [1.0.0] - unreleased` with an HTML comment `<!-- dated and tagged in public-release phase 6 -->`
  and an `### Added` list of ~15–25 user-facing bullets derived from the folder names in
  `plans/complete/mvp/` (01–13) and `plans/complete/` (journal grants, multi-role people, question
  waiting, reactions, removing people, public/private questions, steward password reset, voice
  capture + transcription, photos, demo seed, backups, export/import, search, email notifications,
  offline PWA sync, About screen + source link, …). Plain language, GLOSSARY terms, no internal
  plan numbers, no infra details. `### Security` — one bullet summarising the public-release
  hardening (link `docs/ops/HARDENING.md`). Footer link `[1.0.0]: https://github.com/TheGeneCode/EverTold/releases/tag/v1.0.0`.
- Prepend to `plans/public-release/phase-04-readme-docs-restructure.md` a
  `## Notes for future plans (from phase 3)` section (≤6 bullets): `CONTRIBUTING.md` § Development
  setup is canonical — README links it; `docs/ops/SECURITY.md` is now `docs/ops/HARDENING.md`;
  `EVERTOLD_SOURCE_URL` must stay in the README env table; About screen is `/about-evertold`
  (screenshot candidate); version source is `backend/src/evertold/__init__.py`. Also add one
  bullet to `plans/public-release/phase-06-history-rewrite-go-public.md` notes (create the same
  heading if absent): if the public repo is not named `TheGeneCode/EverTold`, update the
  `source_url` default in `config.py`, `UPSTREAM_SOURCE_URL` in `frontend/src/lib/about.ts`,
  `.env.example`, and the URLs in `SECURITY.md`, `CODE_OF_CONDUCT.md`, `.github/ISSUE_TEMPLATE/config.yml`, `CHANGELOG.md`; date the 1.0.0 entry when tagging.

### Step 7 — Third-party licence audit
**Model:** sonnet — judgment on licence compatibility.
- Bundled assets: `frontend/static/icons/*`, `frontend/src/lib/assets/favicon.svg` (check
  `git log --format='%h %s' -- <path>` — created in-repo), fonts (none bundled: `layout.css`
  uses system Georgia), `backend/src/evertold/prompts/reservoir_seed.json` (confirm prompt text
  is original — check the file's first commit message and any source note in
  `prompts/reservoir.py`; if any text is copied from a third party, stop and report).
- Dependencies (one-off, not added to the project):
  `cd backend && uv run --with pip-licenses pip-licenses --from=mixed --order=license`,
  `cd worker/transcriber && uv run --with pip-licenses pip-licenses --from=mixed --order=license`,
  `cd frontend && npx --yes license-checker-rseidelsohn --production --summary`. `genekit` is MIT.
  Flag anything not GPLv3-compatible (e.g. GPL-2.0-only, SSPL, BUSL, CC-BY-NC, "UNLICENSED"/unknown).
- Only if a bundled (not merely depended-upon) third-party asset needs attribution, write
  `THIRD_PARTY_NOTICES.md`; otherwise write nothing and record "audit clean on <date>" as one
  line in `CONTRIBUTING.md` § Licence of contributions (so the result is findable). Any
  incompatible dependency → stop and report to the human; do not swap dependencies in this phase.

### Step 8 — Policy-document guard test
**Model:** sonnet — small pure test file.
`backend/tests/test_repo_policy_docs.py` (pure file reads, `REPO_ROOT` as in `test_env_example.py`).
Tests per the table below.

## Tests
No fixtures — pure reads of repo files.

| Test | Setup | Expected |
|---|---|---|
| `test_policy_files_exist` | — | `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `CHANGELOG.md`, `.github/pull_request_template.md`, `.github/ISSUE_TEMPLATE/{bug_report,feature_request,config}.yml` all exist |
| `test_policy_files_publish_no_email_address` | regex `[\w.+-]+@[\w-]+\.[\w.]+` over the files above | no match (F1 — private reporting only) |
| `test_security_policy_points_at_private_reporting` | read `SECURITY.md`, `.github/ISSUE_TEMPLATE/config.yml` | both contain `/security/advisories/new` |
| `test_no_live_link_to_renamed_security_record` | walk tracked text files via `git ls-files` (subprocess) excluding `plans/complete/`, `docs/archive/` | none contains `ops/SECURITY.md`; `docs/ops/HARDENING.md` exists, `docs/ops/SECURITY.md` does not |
| `test_code_of_conduct_is_covenant_2_1_with_contact_filled` | read `CODE_OF_CONDUCT.md` | contains `version 2.1`; no `[INSERT` placeholder left |
| `test_changelog_has_current_version` | read `CHANGELOG.md`, `evertold.__version__` | contains `## [Unreleased]` and `## [{__version__}]` |

## Verification
- `just check-fast` (lint at 0 warnings + unit tests, both stacks + worker) — the only tier this
  docs-and-one-test phase needs; no e2e, no matrix (no UI or shell changes).
- `git grep -n "ops/SECURITY.md" -- . ':!plans/complete' ':!docs/archive'` → no output.
- Smoke (intent): open each new root file and the issue forms in the VS Code markdown/YAML
  preview; confirm the bug form's fields and the security contact link read correctly; confirm
  `CONTRIBUTING.md`'s setup commands match `justfile` recipe names exactly (`just --list`).
