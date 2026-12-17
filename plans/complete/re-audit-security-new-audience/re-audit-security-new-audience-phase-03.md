## Phase Context
Phase 3 of 3. Strategy, findings table, verified and accepted lists:
`plans/re-audit-security-new-audience/strategy-re-audit-security-new-audience.md`. Phases 1–2
shipped the mechanisms. Phase 1: `ProxyTrust` (`off|cloudflare|forwarded`) plus
`EVERTOLD_TRUSTED_PROXY_HOPS`, uvicorn pinned to `--no-proxy-headers --workers 1`, prod compose
forcing safe values with digest-pinned sidecars, and `Settings.insecure_setting_warnings()`.
Phase 2: help-contact phone for recognised browsers only, the 12-character setup-code floor,
OpenAPI routes off, and `middleware/cross_origin.py`. This phase writes them down for
strangers. It adds a threat model, a deployment-shape table that public-release phase 5
consumes, the verified and accepted record, the fork-safety comment, and the GitHub settings
checklist for go-public. Run after `re-audit-security-new-audience-phase-02.md` is complete
and green. Sized for one `/implement-plan` session; if interrupted, re-run
`/implement-plan <this file>` and it resumes from its checkpoint.

# Plan: The written record

## Context
`docs/ops/SECURITY.md` opens with "what protects Evertold once it's reachable … through the
Cloudflare Tunnel", which is written for one deployment run by its author. A stranger needs
four things from it: what the app defends against and what it does not, which proxy setting
matches their network, and what was checked and deliberately left alone. The go-public
checklist also needs the exact GitHub settings to switch on. After this phase, a stranger
can read one doc and choose a safe configuration. Public-release phase 5 can then write
non-Cloudflare runbooks against a settled table.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Security reference | `docs/ops/SECURITY.md`. Headings: intro :1-7, `## Response headers` :8, `## The EVERTOLD_TRUSTED_PROXY contract` :43-60, `## Rate limits` :77-102, `## First-run setup` :166-177, `## Accepted advisories` :220, `## What is deliberately not done` :226-242 |
| Findings, verified and accepted lists (source text) | `plans/re-audit-security-new-audience/strategy-re-audit-security-new-audience.md` § Audit findings |
| Auto-merge workflow | `.github/workflows/dependabot-auto-merge.yml:1-35` |
| CI cache use | `.github/workflows/ci.yml` (`setup-uv` `enable-cache`, `setup-node` `cache: npm`) |
| Go-public checklist prompt | `plans/public-release/phase-06-history-rewrite-go-public.md` (item 6 at :55-58; `## Notes from phase 1` at :80) |
| Next release phase | `plans/public-release/phase-03-oss-must-haves.md` (prepend notes; see the phase-02 file's top for the shape) |
| Release index | `plans/public-release/README.md:67-74` (phase table) |
| Backlog | `docs/BACKLOG.md` (next issue number 51) |

## Approach
This phase is edit-only documentation plus one workflow comment, with no code. SECURITY.md
gets a threat model at the top and becomes the document for every deployment shape, not just
the tunnel: retitled, with the proxy contract rewritten around a shape table. The re-audit's
verified and accepted lists go in as short, mechanism-plus-file entries, so a future
auditor starts from them instead of re-deriving them. The GitHub settings go into
public-release phase 6's prompt file, because the repo is still private and phase 6 applies
them by hand. Rejected: a separate `THREAT-MODEL.md`. The phase-02 prompt asks for it at the
top of SECURITY.md, and a second file would drift.

## Implementation Steps
**Model profile:** 0 opus · 4 sonnet · 0 haiku

### Step 1 — SECURITY.md: title, intro, threat model
**Model:** sonnet — prose from a fully specified outline.
`docs/ops/SECURITY.md:1-7`: retitle to `# Security: threat model, edge, and trust boundaries`.
Rewrite the intro in 2–3 sentences: this is the reference for anyone exposing an instance,
whether through a Cloudflare Tunnel, their own reverse proxy, a VPN, or a LAN. Then insert
`## Threat model` before `## Response headers`, at about 40 lines and no more, with these
subsections:
- **Scope.** One family per instance. There is no multi-tenant isolation, and an instance
  never hosts two unrelated families.
- **Assets** (most valuable first): entries and attachments (memories, including private
  entries and drafts); session, claim, invite, reset and device tokens; the Steward's
  password and email (the email is the reset channel); people's emails and phone numbers;
  the data-volume secrets (`link_secret`, unsubscribe key, `setup_code`).
- **Actors and what stops each one**, as a table: actor | can | stopped by (link the section).
  Rows:
  - **Internet stranger** who knows every route from the public source. Can reach the
    unauthenticated routes. Stopped by: setup code, rate limits keyed by proxy mode,
    one-outcome errors, the help-contact gating, the cross-site guard, and no dev routes in
    the prod profile.
  - **Curious Viewer** with a valid session. Stopped by: the single visibility predicate,
    export scope, and prompt redaction.
  - **Revoked or lost device.** Stopped by: session revocation at the chokepoint and sync
    reach-change resync.
  - **Malicious import file.** Stopped by: the reader's size, member and symlink rules,
    journal binding, and re-sniffing.
  - **Sibling site on the same domain.** Stopped by: the `Sec-Fetch-Site` guard.
  - **Compromised dependency or action.** Stopped by: lockfiles, digest and SHA pins,
    weekly audit, Dependabot.
  - **Someone on the network path.** Stopped by: TLS at the edge. On plain-HTTP LAN
    deployments this is not covered, and the app warns at boot.
- **Trust boundaries**: the ingress (tunnel, proxy, or direct, per
  `EVERTOLD_TRUSTED_PROXY`); the session cookie; the Steward role; the data volume (disk and
  restic repository); the transcriber token between two processes.
- **Out of scope**, stated plainly: host or container-runtime compromise; a malicious
  Steward (they administer everything and their export includes private entries by design,
  ARCHITECTURE §Export/Import); a malicious Journaler reading their own journal; physical
  access to an unlocked elder device; denial of service beyond the in-process rate limits;
  side channels on shared hardware.

### Step 2 — SECURITY.md: deployment shapes, new mechanisms, verified and accepted
**Model:** sonnet — specified edits across named sections.
In `docs/ops/SECURITY.md`:
- **Replace** `## The EVERTOLD_TRUSTED_PROXY contract` (:43-60). Describe the three modes and
  `EVERTOLD_TRUSTED_PROXY_HOPS` exactly as `auth/ratelimit.py::client_ip` implements them:
  rightmost hop, every failure goes to the direct peer, no leftmost fallback, legacy `0`/`1`
  aliases. Say that uvicorn runs `--no-proxy-headers --workers 1` and why. Then add the
  **deployment-shape table**:

  | Shape | `EVERTOLD_COOKIE_SECURE` | `EVERTOLD_TRUSTED_PROXY` | `…_HOPS` | Must also be true |
  |---|---|---|---|---|
  | Local development (`just dev-api`, compose override on 127.0.0.1) | `1` (browsers treat `localhost` as secure) | `off` | — | — |
  | Plain-HTTP LAN (`http://192.168.x.y:8081`) | `0` (boot warns) | `off` | — | Trusted network only: cookies travel in clear |
  | Cloudflare Tunnel (`docker-compose.prod.yml`, NAS or VPS) | forced `1` | forced `cloudflare` | — | No published port: the override file is not loaded |
  | Your own TLS reverse proxy (Caddy, nginx, Traefik) | `1` | `forwarded` | number of proxies you run (usually `1`; `2` if a CDN sits in front of yours) | The app port is reachable **only** from the proxy |
  | Tailscale, tailnet only (`http://host:port` over WireGuard) | `0` | `off` | — | — |
  | Tailscale Serve / Funnel (https) | `1` | `forwarded` | `1` | Check with one request that the logged client address is yours |

  Follow the table with the two failure modes in a short paragraph each. Mode `off` behind a
  proxy puts every visitor in one bucket, so a stranger can lock out login for the family.
  Any trusting mode on a directly reachable port lets a caller choose their own address.
- **Rate limits table** (:79-86): add rows for password reset (`/api/auth/forgot`,
  `/api/auth/reset`, `EVERTOLD_PASSWORD_RESET_ATTEMPTS_PER_HOUR`, default 10, client
  address), attachment uploads (`EVERTOLD_ATTACHMENT_UPLOADS_PER_HOUR`, default 200, device
  session), and transcriber bad-token attempts (fixed, client address; see § Transcriber
  token). Check each default against `backend/src/evertold/config.py` and the transcriber
  constant against `api/transcriber.py` before writing it.
- **First-run setup** (:166-177): add one sentence. An operator-chosen
  `EVERTOLD_SETUP_CODE` must have at least 12 letters or digits; shorter codes are refused at
  boot, and a code made only of separators counts as unset.
- **New section** `## Cross-site requests`, after § Emailed links. Cover `SameSite=Lax`, why
  a sibling subdomain is "same-site", what `middleware/cross_origin.py` refuses (unsafe
  methods on `/api/*` with `Sec-Fetch-Site` `cross-site`/`same-site`, refused with 403),
  and why a missing header passes.
- **New section** `## What a stranger can learn without signing in`. Name each public route
  and its answer: `/api/health` gives status, version and schema revision (the version is
  public via the About screen anyway). `/api/auth/status` says whether setup is complete.
  `/api/auth/help-contact` gives the Steward's name, plus the phone only for a browser that
  has held a session here. A failed `/api/auth/claim` gives the Steward's name. No OpenAPI
  or Swagger routes are mounted.
- **New section** `## Boot-time warnings and the production profile`. Name
  `Settings.insecure_setting_warnings()` and its seven conditions, the existing
  https-mode refusal (`_dev_surfaces_refused_in_production`), and the values
  `docker-compose.prod.yml` forces through `environment:`.
- **New section** `## Re-audit for public release (2026-12)`, placed before § Accepted
  advisories. Copy the strategy's **Verified, no change** list as bullets of one line each,
  mechanism plus file, trimmed rather than pasted whole.
- **What is deliberately not done** (:226): append the strategy's **Accepted** bullets, each
  with its reason. Include: no osv-scanner and why; transcriber routes on public ingress;
  in-memory limiter; claim page names the Steward; e2e artifacts; unthrottled cheap reads.

### Step 3 — Workflow comments
**Model:** sonnet — comment-only YAML edits.
`.github/workflows/dependabot-auto-merge.yml`:
- Above the job's `if:` (:29), add a comment block explaining why it is fork-safe under
  `workflow_run`. The run executes in the base repo with secrets (the PAT), so it must never
  act on code from a fork. `head_repository.full_name == github.repository` rejects every
  fork PR, `actor.login == 'dependabot[bot]'` rejects every human-triggered run, and the
  `dependabot/github_actions/` prefix limits it to SHA-pinned action bumps. `head_branch`
  and `head_sha` reach shell steps only through `env:`, never as inline `${{ }}` in `run:`,
  so a crafted branch name cannot inject commands. Before writing that last claim, grep the
  file to confirm it is true. If any `run:` interpolates `${{ github.event.* }}` directly,
  move it to `env:` in this step.
- Header line 4 ("Private repos on GitHub Free have no native auto-merge …"): add
  "(true while private; once public, native auto-merge and required checks exist, see
  plans/public-release/phase-06-history-rewrite-go-public.md § Notes from phase 2)".
`.github/workflows/ci.yml`: above the first `enable-cache: true`, add a one-line comment saying
caches written by a `pull_request` run are scoped to that PR's ref and cannot be restored
by `main`, so a fork PR cannot poison them.

### Step 4 — Release-plan notes and backlog
**Model:** sonnet — doc edits with exact content.
- `plans/public-release/phase-06-history-rewrite-go-public.md`: append
  `## Notes from phase 2` (after `## Notes from phase 1`) containing the **GitHub security
  settings checklist** that item 6 applies, as numbered UI paths:
  1. Settings → Code security: Private vulnerability reporting **on**; Dependency graph **on**; Dependabot alerts **on**; Dependabot security updates **on**; Secret scanning **on**; Push protection **on**.
  2. Settings → Actions → General: Workflow permissions **Read repository contents and packages**; "Allow GitHub Actions to create and approve pull requests" **off**; Fork pull request workflows from outside collaborators **Require approval for all outside collaborators**; "Require actions to be pinned to a full-length commit SHA" **on** if offered (every `uses:` already is, `tests/test_env_example.py::test_every_workflow_action_is_sha_pinned`).
  3. Rules → Rulesets → `main`: block force pushes; block deletion; require status checks `Backend (lint + tests)`, `Frontend (lint + typecheck + unit + build)`, `Secret scan (gitleaks, full history)` (names from `.github/workflows/ci.yml`; confirm them against the first green run on the new repo).
  4. Re-create `DEPENDABOT_AUTOMERGE_TOKEN` as a fine-grained PAT scoped to the new repo only (Contents, Pull requests, Workflows: read/write), stored as both an Actions and a Dependabot secret; revoke the old one.
  5. Optional follow-up, not a gate: public repos get native auto-merge and required checks, so `dependabot-auto-merge.yml` could become `gh pr merge --auto`.
  Also add, in two lines: phase 2 forced safe values in `docker-compose.prod.yml`, so the
  NAS re-point needs no `.env` edits; and `EVERTOLD_TRUSTED_PROXY=1` in an old `.env` still
  means `cloudflare`.
- `plans/public-release/phase-03-oss-must-haves.md`: prepend `## Notes for future plans (from phase 2)`
  in the same shape as phase-02's top section. Entry points: `docs/ops/SECURITY.md` §
  Threat model (SECURITY.md at the repo root should link here and not restate it), and §
  deployment-shape table (phase 5 consumes it). Gotchas: the About screen will show the
  version, which § What a stranger can learn already accounts for. Any new public route
  must be added to that section. New unsafe `/api` routes are covered by the cross-site
  guard automatically.
- `plans/public-release/README.md` phase table row 2: append ` ✓` to the Outcome cell,
  matching row 1.
- `docs/BACKLOG.md`: add an issue only for findings that phases 1–2 surfaced and did not fix,
  each with its mechanism and file, numbered from 51, then bump "Next issue number". If there
  are none, leave the file unchanged.

## Tests
This phase is documentation-only. The existing guards run in `just check-fast`, and nothing
new is needed:

| Test | Setup | Expected |
|---|---|---|
| `tests/test_env_example.py::test_every_workflow_action_is_sha_pinned` | edited workflows | still passes (comments only) |
| `tests/test_ops_deploy_scripts.py::test_no_root_exec_of_app_python_in_scripts` (pins `docs/ops/`; `ops`-marked, so also run `just test-api-ops`) | edited SECURITY.md | still passes (no new `compose exec app` lines) |
| pre-commit denylist scan (`.githooks/`) | new docs and plan text | no hit: repo-relative paths only, no host or IP values |

## Verification
- `just check-fast`
- `just test-api-ops` (the `docs/ops/` guard in `test_ops_deploy_scripts.py` is `ops`-marked, so `check-fast` skips it)
- `just privacy-scan` (new prose in `docs/` and `plans/` must hold no personal or infra
  identifiers; never print or Read `.publish-denylist`)
- Read-through: open `docs/ops/SECURITY.md` and confirm the threat model fits on one screen.
  Every mechanism named in the shape table, Cross-site requests, What a stranger can learn,
  and Boot-time warnings must exist at the named file, so Grep each symbol.
