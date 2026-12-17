# Strategy: Re-audit security for strangers' deployments
**Verify:** `just check-fast`

## Overview

Evertold's threat model assumed one family NAS behind one Cloudflare Tunnel, run by its author.
Once the repo is public, strangers run it on networks the author has never seen: plain-HTTP
LAN, Caddy/nginx/Traefik, Tailscale, a VPS. Anyone reading the source also knows every
endpoint. The planning session (2026-12-17) re-audited the exposed surface against that
audience. Most of it holds. Tokens, import, attachments, visibility, mail and CI were all
hardened by `plans/complete/security-review-{low,medium}-fixes` and `22 - backend-hardening-log-hygiene`.
What breaks is **ingress trust**, plus a handful of small leaks that only matter once
strangers can find an instance. Three phases, each sized for one `/implement-plan` session:
ingress trust and prod-profile hardening, exposed-surface fixes, then the written record
(threat model, deployment-shape table, GitHub settings checklist).

This is phase 2 of the public-release strategy (`plans/public-release/README.md`). The
paste-in prompt and triage rule are in `plans/public-release/phase-02-app-security-pass.md`.

## Audit findings (planning session, 2026-12-17)

Severity is for a stranger's deployment. "Fix" means a phase below fixes it.

| # | Finding | Mechanism / file | Sev | Outcome |
|--:|---|---|---|---|
| S1 | `EVERTOLD_TRUSTED_PROXY=1` believes a client-supplied `CF-Connecting-IP`, then the **leftmost** `X-Forwarded-For` hop. Behind any proxy other than cloudflared, both are attacker-controlled, so login/claim/bootstrap rate limits can be bypassed and the Steward password or setup code brute-forced. With `0` behind such a proxy, every visitor shares the proxy's bucket, so any stranger can lock the family out of login. | `backend/src/evertold/auth/ratelimit.py::client_ip`, `config.py::trusted_proxy: bool` | High | Fix, phase 1 |
| S2 | uvicorn's own `--proxy-headers` is on by default, and it reads `FORWARDED_ALLOW_IPS` and `WEB_CONCURRENCY` from the environment. A stranger following generic "behind a proxy" advice (`FORWARDED_ALLOW_IPS=*`) makes `request.client.host` spoofable even in mode off. `WEB_CONCURRENCY>1` splits the in-process limiter into one copy per worker and runs every APScheduler job once per worker (duplicate emails). | `scripts/entrypoint.sh:31` | Medium | Fix, phase 1 |
| S3 | Dev surfaces are refused only when `cookie_secure` is on. A plain-HTTP LAN deployment (`COOKIE_SECURE=0`, which is the shape a stranger without a domain uses) gets no refusal and no warning except for the two dev routers. The prod compose profile does not pin dev flags off. | `config.py::_dev_surfaces_refused_in_production`, `docker-compose.prod.yml` app `environment:` | Medium | Fix, phase 1 (prod compose forces safe values; boot WARNING lists every insecure setting) |
| S4 | Sidecar images are tag-pinned (`cloudflare/cloudflared:2026.11.2`, `litestream/litestream:0.5.18`), while every `FROM` is digest-pinned. | `docker-compose.prod.yml:65,91` | Low | Fix, phase 1 (digest-pin; Dependabot's `docker-compose` ecosystem keeps them current) |
| S5 | `GET /api/auth/help-contact` is public and returns the Steward's name **and phone number** to any internet stranger. | `backend/src/evertold/api/auth.py:390` | Medium | Fix, phase 2 (phone only to a recognised browser) |
| S6 | FastAPI's `/docs`, `/redoc` and `/openapi.json` are mounted by default. Swagger UI loads from a CDN, which breaks the no-CDN invariant, and the routes hand a schema map to any scanner. | `backend/src/evertold/main.py:321` | Low | Fix, phase 2 |
| S7 | An operator-chosen `EVERTOLD_SETUP_CODE` has no minimum. A 4-character code on an instance exposed before setup can be brute-forced by a botnet. Each address gets 10 tries/hour, and IPv6 is bucketed per /64. | `config.py::setup_code`, `auth/setup_code.py` | Low | Fix, phase 2 (1–11 normalised characters refused at boot) |
| S8 | The only cross-site request defence is `SameSite=Lax`. A sibling subdomain on a stranger's domain counts as *same-site*, so it can POST `multipart/form-data` (attachment upload, import) with the session cookie attached. | `auth/sessions.py:264`; no Origin/Fetch-Metadata check | Low | Fix, phase 2 (`Sec-Fetch-Site` guard on unsafe `/api/` methods) |
| S9 | `dependabot-auto-merge.yml` is fork-safe (it checks the actor and `head_repository`), but the file does not say why. Its header also says "Private repos on GitHub Free have no native auto-merge", which stops being true at go-public. | `.github/workflows/dependabot-auto-merge.yml:1-15` | Doc | Fix, phase 3 |

**Verified, no change.** Phase 3 records these in `docs/ops/SECURITY.md`:
- Tokens: session, claim, invite and reset tokens are stored as `sha256` only (`auth/tokens.py`). Claim and invite tokens are single-use, re-issue burns the old token, and reset burns every purpose (#33/#34). Comparisons are `hmac.compare_digest` where an equality check is in Python (setup code, transcriber). Claim errors give one outcome for unknown, used and expired tokens. Passwords use argon2 with a 12-character minimum.
- Setup code: when minted, 12 characters from a 31-symbol alphabet (about 2^59). Bootstrap checks the rate limit, then returns 409, then 403.
- Visibility: one predicate (`journals/visibility.py`) with no Steward branch, used by search, sync, export, attachments, reactions, notifications, mail and prompts. Covered by per-path tests plus `test_visibility_property.py`. The Steward-export carve-out is documented and in scope only for the Steward.
- Attachments: magic-byte sniffing with an allowlist (no SVG or HTML), a sandboxed CSP on the blob route, `octet-stream` + `attachment` for anything off the list, ids as filenames, `max_attachment_bytes` (#28).
- Import: the reader never extracts by member name, and declared and streamed size budgets are both enforced. Tests cover traversal, Windows traversal, symlinks, a zip bomb, and journal binding (#29) (`tests/test_import_reader.py`).
- Emailed links: built from `EVERTOLD_PUBLIC_BASE_URL`, never from the `Host` header (`auth/links.py:75,84`), so host-header injection is not possible. SMTP verifies certificates.
- SSRF: the app's only outbound connection is SMTP to an operator-set host, and no URL-shaped setting can be changed from the UI.
- Transcriber token: at least 32 characters, compared with `compare_digest`, failures rate-limited, and the route answers 404 when the feature is off.
- Supply chain: `pip-audit --strict` fails on any advisory and `npm audit --audit-level=high` fails on high/critical (`justfile` `audit`, weekly `audit.yml`). `uv sync --frozen`/`--locked` and `npm ci` everywhere. genekit is pinned to commit `f31ac75` in `backend/uv.lock` on a public repo. Every `FROM` and every `uses:` is digest- or SHA-pinned.
- CI: no `pull_request_target`. Every workflow is `contents: read`. e2e runs on schedule and dispatch only, never on fork PRs. `actions/cache` writes from a PR are scoped to that PR's ref, so `main` cannot restore them.

**Accepted.** Phase 3 records each one with its reason:
- `/api/health` reports the version publicly. The AGPL About screen (public-release phase 3) makes the version public by design.
- `/api/auth/status`, `/api/auth/help-contact` and `/api/health` are unthrottled cheap reads. This follows the existing "no WAF" stance.
- The claim page names the Steward (name only, no phone) for any token string. This keeps the one-outcome rule (#33). A first name is low-value, and the elder holding a dead link needs it.
- The rate limiter lives in process memory and resets on restart.
- e2e Playwright artifacts can hold session cookies for throwaway localhost instances. Those instances no longer exist when the artifact is downloadable.
- `osv-scanner` is not added. `pip-audit` already reads the full `uv export`, which includes genekit's transitive dependencies, and `npm audit` reads `package-lock.json`. osv-scanner would query the same OSV data for the same two lockfiles.
- Transcriber routes are reachable through public ingress. A remote worker on another machine is a supported shape (`docs/ops/TRANSCRIPTION.md`), and the route is gated by a token of at least 32 characters.

**Backlog.** None of the findings needs a `docs/BACKLOG.md` item: each is fixed or accepted. The next issue number stays **51** unless implementation turns up something new. If it does, file it with its mechanism and file, following the triage rule in `plans/public-release/phase-02-app-security-pass.md`.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Proxy trust shape | `EVERTOLD_TRUSTED_PROXY` becomes `off` \| `cloudflare` \| `forwarded`. Legacy `0`/`false`/`no`/blank map to `off`, and `1`/`true`/`yes` map to `cloudflare`. New `EVERTOLD_TRUSTED_PROXY_HOPS` (1–5, default 1) applies to `forwarded` only. | Every deployed `.env` and `docker-compose.prod.yml` keep working. `cloudflare` believes only `CF-Connecting-IP`, the header the edge always overwrites. `forwarded` counts hops **from the right**, because nginx `$proxy_add_x_forwarded_for`, Caddy, Traefik and Go's `ReverseProxy` all append, so only the rightmost N entries were written by proxies you run. |
| Fail direction | Header missing, too few hops, or a value that is not an IP address: use the direct peer | The fallback is one shared bucket, which can be throttled but not spoofed. The leftmost-hop fallback is removed. |
| uvicorn | `--no-proxy-headers --workers 1` in `scripts/entrypoint.sh` | `client_ip()` becomes the single authority on proxy headers. The in-process limiter and APScheduler both assume one process. |
| Prod compose | Its `environment:` forces `EVERTOLD_COOKIE_SECURE=1` and turns off all four dev flags and CSP report-only, next to `EVERTOLD_TRUSTED_PROXY=cloudflare` | `environment:` outranks `env_file`, the precedent set by #40. Prod is correct whatever `.env` says. |
| Insecure-setting signal | Pure `Settings.insecure_setting_warnings() -> list[str]`, logged at WARNING once in `create_app()`. It replaces the two ad-hoc dev-router warnings. | Works in every mode, LAN-HTTP included. A pure function means boundary tests need no app. |
| Help-contact gating | Phone only when the request carries a session cookie or device cookie whose hash matches **any** `DeviceSession` row, revoked or expired included. Otherwise `phone=None` with the real Steward name. | `/needs-link` (expired or revoked session) is exactly the case where the browser still holds both cookies, so the elder UX is unchanged. A stranger gets a first name only. |
| Cross-site guard | Pure ASGI middleware that refuses unsafe methods on `/api/*` when `Sec-Fetch-Site` is `cross-site` or `same-site`. A missing header is allowed. No Origin-vs-Host fallback. | Same approach as Go 1.25 `CrossOriginProtection`. Non-browser clients (transcriber worker, Playwright API context, curl) send no Fetch-Metadata header. An Origin-vs-Host comparison breaks for strangers whose proxy rewrites `Host`. |
| OpenAPI | `FastAPI(docs_url=None, redoc_url=None, openapi_url=None)` | `app.openapi()` still works for `tests/test_schemas_package.py`. Nothing else consumes the routes. |
| Setup-code floor | Normalised length 0 → unset (existing behaviour). 1–11 → refuse at boot. 12 or more → accepted. | 12 matches the minted length and the password minimum. The e2e code (`E2ESETUPCODE`) and test code (`TESTSETUPCODE`) both pass. |

## Architecture Overview

```
backend/src/evertold/
  config.py                    ProxyTrust enum, trusted_proxy_hops, public_base_url check,
                               normalise_setup_code + floor, insecure_setting_warnings()   (p1, p2)
  auth/ratelimit.py            client_ip() per ProxyTrust mode                            (p1)
  auth/deps.py                 is_recognised_browser(request, db)                          (p2)
  auth/setup_code.py           normalise -> config.normalise_setup_code                    (p2)
  api/auth.py                  help_contact gated phone                                    (p2)
  middleware/cross_origin.py   NEW CrossOriginGuardMiddleware                              (p2)
  main.py                      warnings log, OpenAPI off, middleware wiring                (p1, p2)
scripts/entrypoint.sh          --no-proxy-headers --workers 1                              (p1)
docker-compose.prod.yml        forced safe env, digest-pinned sidecars                     (p1)
.env.example, README.md        TRUSTED_PROXY modes + HOPS                                  (p1)
docs/ops/SECURITY.md           threat model, deployment-shape table, verified/accepted     (p3)
.github/workflows/dependabot-auto-merge.yml   fork-safety comment                          (p3)
plans/public-release/phase-03-*.md, phase-06-*.md   notes + GitHub settings checklist      (p3)
backend/tests/test_client_ip.py, test_cross_origin.py, test_help_contact.py   NEW          (p1, p2)
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/http_paths.py::is_api_path` | Path test for the cross-origin middleware, the same one `SecurityHeadersMiddleware` uses |
| `backend/src/evertold/middleware/body_limit.py` | Shape of a pure-ASGI middleware with a JSON refusal |
| `backend/src/evertold/auth/tokens.py::hash_token` | Cookie → hash lookups for `is_recognised_browser` |
| `backend/src/evertold/people/service.py::help_contact`, `NO_STEWARD_NAME` | Unchanged source of the name and phone |
| `backend/tests/test_ops_compose.py::_run_compose`, `token_env_file` | Merged-compose assertions |
| `backend/tests/test_security_headers.py:329-490` | The existing `client_ip` tests, moved to `test_client_ip.py` and rewritten for the modes |
| `backend/tests/factories.py::steward_client`, `login_as` | Signed-in clients |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `re-audit-security-new-audience-phase-01.md` | Ingress trust & prod profile | S1–S4 fixed | — |
| 2 | `re-audit-security-new-audience-phase-02.md` | Exposed-surface fixes | S5–S8 fixed | 1 (both edit `config.py`, `main.py`) |
| 3 | `re-audit-security-new-audience-phase-03.md` | The written record | S9; threat model; deployment-shape table; verified/accepted lists; phase-03/06 notes | 1, 2 (documents their mechanisms) |

## Deferred / Out of Scope for v1

- New auth features (2FA, SSO), Cloudflare Access, multi-tenant isolation (one family per instance).
- Applying GitHub settings. Phase 3 only writes them into public-release phase 6's checklist, because the repo is still private.
- Rewriting the ops runbooks for non-Cloudflare shapes. That is public-release phase 5, which consumes the deployment-shape table phase 3 writes.
- A shared or persistent rate limiter (Redis, SQLite-backed). Recorded as accepted.

## End-to-End Verification

1. After each phase: `just check-fast`. Phase 1 also runs `just test-api-ops` (it changes compose and entrypoint).
2. After phase 1: `docker compose -f docker-compose.yml -f docker-compose.prod.yml config` with a `.env` holding `EVERTOLD_DEV_SEED_API=1` and `EVERTOLD_TRUSTED_PROXY=0` shows the app's merged environment as `EVERTOLD_DEV_SEED_API=0` and `EVERTOLD_TRUSTED_PROXY=cloudflare`, and both sidecar images carry `@sha256:`.
3. After phase 2: run the dev server with `just dev-api`, then:
   - `curl -s localhost:8000/api/auth/help-contact` with no cookies returns `"phone": null`.
   - `curl -s -o /dev/null -w '%{http_code}' localhost:8000/docs` serves the SPA shell or 404, never Swagger.
   - `curl -X POST -H 'Sec-Fetch-Site: cross-site' localhost:8000/api/auth/logout` returns 403.
4. Human, before go-public: `just check-full`.
