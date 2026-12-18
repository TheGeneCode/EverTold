## Notes for future plans (from phase 3)
- `CONTRIBUTING.md` § Development setup is canonical; the README links it instead of duplicating.
- the old security record was renamed to `docs/ops/HARDENING.md`; the root `SECURITY.md` is the policy.
- `EVERTOLD_SOURCE_URL` must stay in the README env table.
- The About screen is `/about-evertold` (screenshot candidate).
- The version source is `backend/src/evertold/__init__.py`.

# Phase 4 — README rewrite and docs restructure

Builds on Phase 3 (README links LICENSE, CONTRIBUTING, SECURITY). Findings F10, F12.
Paste into `/plan-feature`:

---

/plan-feature Rewrite `README.md` for a stranger and move its reference material into `docs/`,
so that every public document is current, findable, and as clear as it can be. Today the README
is 90 KB — a pitch, a stale status, a dev manual, a config table, a full REST API reference and
screen-by-screen UX notes in one file — written for the author.

Requirements:
- **Audience and test.** Primary reader: a tech-comfortable family member (a would-be Steward)
  deciding whether to run this for their parents. Secondary: a developer deciding whether to
  contribute. A reader must answer within the first screen: what it is, who it's for, what it
  costs, what they need to run it, and where to go next.
- **New README (target ≤ ~12 KB)**, roughly: name + one-line description + badges (CI, E2E,
  licence); 3–4 screenshots; "Why" (the pitch, minus commercial competitor pricing claims that
  will go stale — or date them); feature list reflecting what actually shipped (photos, voice
  capture/transcription, reactions, follow-up questions, search, export/import, print keepsake,
  offline PWA, email — verify each against `plans/complete/` and the code, do not trust the old
  scope list); "What you need" (a always-on machine with Docker; optional domain + Cloudflare
  Tunnel; optional SMTP); Quickstart (link to phase 5's verified quickstart — keep 5 lines inline);
  privacy stance (self-hosted, no analytics/trackers/CDN, Steward cannot read private entries,
  export always works); docs map; contributing / security / licence lines. Remove "Working title",
  "Status: scaffolding", and the `plans/mvp/` link. Keep the name Evertold.
- **Move, don't lose.** Every section of the current README lands somewhere, verified by a
  heading-by-heading mapping table in the plan:
  - §Development, §Task recipes, §Continuous integration, §Reproducing CI locally, §Demo
    environment, §Test-state checkpoints, §Frontend shape, §How the build works →
    `CONTRIBUTING.md` (phase 3) or a new `docs/DEVELOPMENT.md` it links to.
  - §Configuration, §Email, §Health check, and the Deploy env table → `docs/CONFIGURATION.md`
    (single table of every `EVERTOLD_*` / compose variable: name, required, default, meaning).
  - Every `### … API` section (accounts, claim links, Steward admin, journals/entries,
    attachments, sync, search, export, import) → `docs/API.md`, with a note on whether FastAPI's
    generated OpenAPI is exposed in prod (check `backend/src/evertold/main.py`) and how to view it
    in dev.
  - §Steward / Journaler / Viewer screens, §Installing it (PWA), §The print keepsake → a
    user-facing `docs/USER-GUIDE.md` written for the Steward who will teach the elder (plain
    language; this is the doc a non-developer reads).
  - §Production shape, §Deploy → `docs/ops/DEPLOY.md` (phase 5 generalises it).
- **`docs/README.md` index**: one line per doc saying who it is for. Mark internal design records
  (`RESEARCH.md`, `UX-AUDIT.md`, `TEST-PERFORMANCE.md`, `plan-notes.md`, `plans/`) as such so
  strangers don't mistake them for user docs.
- **Screenshots.** Generate from the demo seed (README §Demo environment, `scripts/demo.ps1`,
  `backend/src/evertold/demo_seed/`) with a small Playwright script at an iPhone viewport and a
  desktop viewport — Today's Question (Journaler), the editor, a Viewer reading an entry, the
  Steward people screen. Fictional demo personas only. Commit PNGs under `docs/images/` sized for
  the web (≤ ~200 KB each); alt text on every image. Make the script re-runnable
  (`just screenshots`) so they don't rot.
- **Clarity pass on every public doc touched**: short sentences, terms exactly as in
  `GLOSSARY.md`, no "future-you"/"the NAS" where "your server" is meant, every command
  copy-pasteable, every relative link resolves.
- **Guard against rot.** A backend test (or extend `test_env_example.py`) asserting every
  setting the app reads appears in `docs/CONFIGURATION.md`; a markdown relative-link checker over
  `*.md` outside `plans/complete/` (pure Python, stdlib) wired into `check-fast`.

Tests: link-checker unit tests (broken file link, broken `#anchor`, external URLs skipped);
config-doc coverage test. Verification: `just check-fast`; render README on GitHub's preview or
`gh markdown-preview` if available; manual read-through checklist in the plan.

Out of scope: rewriting ops runbooks' content (phase 5), architecture doc changes beyond fixing
links and stale scope statements in `docs/ARCHITECTURE.md` §Milestones.
