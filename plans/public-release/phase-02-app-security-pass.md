## Notes for future plans (from phase 1)
- Entry points: `just privacy-scan` (maintainer-only, untracked `.publish-denylist`), `just secret-scan` (gitleaks, full history), `.gitleaks.toml` (default rules + two fixture allowlists scoped by rule + path + line, never by SHA), hooks in `.githooks/` (enabled by `just install-hooks`).
- NAS scripts now require `EVERTOLD_NAS_HOST` / `EVERTOLD_NAS_USER` via env or `.env` (`scripts/lib/NasConfig.ps1`); no host is baked into tracked files.
- Agents must never print or Read `.publish-denylist`.
- New plans and docs must use repo-relative paths, or the pre-commit denylist scan blocks them.

# Phase 2 — App security pass for strangers' deployments

Builds on Phase 1. Can swap with Phase 3. Existing work to build on, not redo:
`docs/ops/HARDENING.md` (headers/CSP, trusted proxy, body ceilings, rate limits, setup code,
logging, unprivileged container, accepted advisories), `plans/complete/security-review-*`,
`plans/complete/22 - backend-hardening-log-hygiene`, `.github/workflows/audit.yml`.
Paste into `/plan-feature`:

---

/plan-feature Re-audit Evertold's security for its new audience: strangers who self-host it
on hardware and networks the author has never seen, and readers of the source who now know
every endpoint. Until now the threat model assumed one family NAS behind one Cloudflare Tunnel,
operated by its author. Find and fix what breaks when that assumption goes; record the rest.

Requirements:
- **Safe-by-default config.** Walk every setting in `backend/src/evertold/config.py` (or
  wherever `EVERTOLD_*` settings load — check) against `.env.example` and the prod compose
  file. For each dev-only switch (`EVERTOLD_DEV_SEED`, `EVERTOLD_DEV_MAILBOX`, demo seed,
  anything that mints data or relaxes auth), prove it is off unless explicitly enabled and that
  the prod compose profile refuses or warns loudly when it is on. Check secure-cookie defaults
  when the app runs *without* Cloudflare (plain LAN HTTP, a reverse proxy other than
  cloudflared, Tailscale) — `EVERTOLD_TRUSTED_PROXY` must fail closed. Check the first-run
  setup-code flow (`auth/setup_code.py`) on an instance exposed before setup.
- **Code-level review of the exposed surface**, prioritised by blast radius: auth + claim /
  invite / device / reset tokens (hashing, single use, expiry, revocation, timing-safe compare,
  enumeration via different error codes); Steward-vs-private-entry isolation (the visibility
  predicate is the crown jewel — confirm every read path, including search snippets, export,
  attachments, sync pull, uses it); attachment upload (MIME sniffing vs declared type, size caps,
  SVG/HTML served inline, path handling, `Content-Disposition`); import of export zips (zip-slip,
  zip bombs / ratio caps, symlinks, oversized JSON, FK forgery into another journal); email
  links (host-header injection in generated URLs); rate limits on every unauthenticated route;
  SSRF via any URL setting (healthcheck ping, SMTP); transcriber token (`docs/ops/HARDENING.md`
  §Transcriber token). Use the `/security-review` skill's method as the checklist backbone.
- **Supply chain.** `uv` lock + `npm` lock audits are in `audit.yml` — confirm they fail the
  build on high/critical, add `osv-scanner` over both lockfiles if it adds coverage; confirm all
  actions and base images are pinned by digest/SHA (cloudflared and litestream are tag-pinned in
  `docker-compose.prod.yml` — decide whether to digest-pin); confirm the backend's git
  dependency `genekit` is pinned to a tag on a public repo (it is: `py-v0.5.0`) and resolvable by
  strangers without credentials.
- **CI under a public repo.** Re-verify: no `pull_request_target`; `workflow_run` in
  `.github/workflows/dependabot-auto-merge.yml` guards on actor + `head_repository` (it does —
  keep, and add a comment saying why it is fork-safe); no secrets reachable from fork PR jobs;
  cache poisoning from fork PRs (`actions/cache` keys) considered; e2e workflow does not upload
  artifacts containing seeded tokens/cookies.
- **Threat model doc.** Add a short "Threat model" section at the top of
  `docs/ops/HARDENING.md`: assets (memories, tokens, Steward email), actors (internet stranger,
  curious Viewer, revoked device, malicious import file, compromised dependency), trust
  boundaries, and what is explicitly out of scope (host compromise, malicious Steward).
- **GitHub settings checklist** (written into phase 6's checklist, not applied now — the repo
  is still private): private vulnerability reporting, secret scanning + push protection,
  Dependabot alerts + security updates, branch protection on `main` (required checks, no force
  push), "Require approval for all outside collaborators" on fork PR workflows, default
  `GITHUB_TOKEN` read-only.

Triage rule: fix Critical/High in this phase (split into extra phases if they exceed one
session); Medium/Low that fit in ~50 lines each get fixed too; the rest become numbered issues in
`docs/BACKLOG.md` (next number is in that file) with mechanism + file. Anything "accepted"
goes into `docs/ops/HARDENING.md` §Accepted advisories / §What is deliberately not done with a reason.

Tests: one regression test per fixed finding at the right layer (pure function or Pydantic model
for boundary cells; one endpoint test per branch — see CLAUDE.md Test layering). Import hardening
gets a fixture zip per attack (slip path, symlink, ratio bomb, cross-journal FK). Verification:
`just check-fast`; `just test-api-ops` if compose/scripts change.

Out of scope: new auth features (2FA, SSO), Cloudflare Access, multi-tenant isolation (Evertold
is single-family per instance — say so in the threat model).
