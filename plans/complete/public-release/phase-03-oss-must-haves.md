## Notes for future plans (from phase 2)
- Entry points: `docs/ops/HARDENING.md` § Threat model (the repo-root SECURITY.md should link there, not restate it) and § Deployment shapes (phase 5 consumes that table for non-Cloudflare runbooks).
- The About screen will show the version; § What a stranger can learn without signing in already accounts for it. Any new public route must be added to that section.
- New unsafe `/api` routes are covered by the cross-site guard automatically.

# Phase 3 — Open-source must-haves (files + the licence's product requirement)

Builds on Phase 1. Can swap with Phase 2. Findings F8, F9 in `plans/public-release/README.md`.
Paste into `/plan-feature`:

---

/plan-feature Add everything a public AGPL-3.0 project needs before strangers arrive: the
licence and the in-app source offer it requires, a private way to report vulnerabilities, a
contribution path, and a version a bug report can cite.

Requirements:
- **Licence.** `LICENSE` with the verbatim AGPL-3.0 text (fetch the canonical text from
  gnu.org; do not retype). `license = "AGPL-3.0-or-later"` (PEP 639 form — check what the
  `uv`/hatch build backend in `backend/pyproject.toml` accepts) in `backend/pyproject.toml` and
  `worker/transcriber/pyproject.toml`; `"license": "AGPL-3.0-or-later"` in
  `frontend/package.json` (keep `"private": true` — it blocks accidental npm publish, which is
  unrelated to the repo being public). Decide in-plan whether to add SPDX headers to source files
  (recommend: no — a root `LICENSE` + manifest fields suffice; headers are churn). Confirm every
  bundled third-party asset (fonts, icons, seeded prompt text in the reservoir, any vendored
  code) is AGPL-compatible and attributed; add `THIRD_PARTY_NOTICES.md` if anything needs it.
  Check `genekit`'s licence is compatible.
- **AGPL §13 source offer — product must-have.** An **About** screen reachable from every role's
  shell (Steward, Journaler, Viewer) via existing navigation — no hamburger, bottom-bar rules per
  `docs/UX-PRINCIPLES.md` apply (likely a row in an existing settings/"More" screen, not a new
  tab — find the analogous screen in `src/lib/shell/` and `src/routes/`). It shows: app name,
  version, short licence line, and a "Source code" link. The source URL comes from a backend
  setting (`EVERTOLD_SOURCE_URL`, default the public repo URL) exposed via `/api/health` or a
  small `/api/about` — an operator running a modified fork must be able to point it at *their*
  source; document that obligation in `.env.example` (comment above the key) and the config
  docs. Copy goes in the central strings module, plain language, elder-readable ("Evertold is
  free software. You can see and copy the code that runs it.").
- **Version.** One source of truth for the app version (backend `pyproject` `version` today is
  `0.1.0`, frontend `0.0.1`) — pick the backend, surface it in `/api/health` (already reports
  `version`) and on the About screen; frontend `package.json` version is informational. Add
  `CHANGELOG.md` (Keep a Changelog format) with a `1.0.0` entry summarising shipped capability
  (derive from `plans/complete/` folder names and `docs/archive/`), dated at release in phase 6.
- **`SECURITY.md` (root).** Supported versions (latest release only), report via GitHub private
  vulnerability reporting (no personal email address), what to include, response expectations
  phrased as best-effort (single maintainer, hobby project), scope pointer to the threat model in
  `docs/ops/HARDENING.md`. Make clear the root file is the policy and `docs/ops/HARDENING.md` is
  the engineering record — consider renaming the latter to `docs/ops/HARDENING.md` to avoid two
  files named SECURITY; if renamed, update every link (grep).
- **`CONTRIBUTING.md`.** Who the project is for and what contributions fit (point to
  `docs/FUTURE-IDEAS.md` and the elder-first invariants), dev setup in the fewest commands
  (lift from README §Development — phase 4 then links here instead of duplicating), the
  verification tiers (`just check-fast` before a PR; what CI runs), the GLOSSARY rule, commit
  style used in `git log` (Conventional Commits), "memories are sacred" invariants a PR must not
  break, and that AI-agent conventions live in `.claude/CLAUDE.md`. Licensing of contributions:
  inbound = outbound (AGPL), no CLA.
- **`CODE_OF_CONDUCT.md`** — Contributor Covenant 2.1 verbatim, enforcement contact = GitHub
  reporting / maintainer via private advisory, not a personal email.
- **Templates.** `.github/ISSUE_TEMPLATE/` bug report (version from About screen, device +
  browser, role, steps, "do not paste journal content or tokens") and feature request (points
  at FUTURE-IDEAS first), `config.yml` routing security issues to private reporting;
  `.github/pull_request_template.md` with the tier checklist.

Tests: Vitest for the About screen's data loader/source-URL fallback; one backend test that the
about/health payload carries `version` and the configured source URL (default + override);
`test_env_example.py` stays green with the new key; Playwright: extend an existing shell spec so
each role reaches About and sees the source link (name the spec in the plan). Verification:
`just check-fast`, `just check-e2e-smoke <the extended spec>`, `just test-matrix-fast` (touches
shell navigation).

Out of scope: publishing a container image (decide in phase 6), docs restructure (phase 4),
translations.
