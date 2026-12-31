# Hardening: threat model, edge, and trust boundaries

The vulnerability-reporting policy is the root [SECURITY.md](../../SECURITY.md); this file is
the engineering record behind it.

This is the reference for anyone exposing an Evertold instance, whether through a Cloudflare
Tunnel (`docs/ops/DEPLOY.md`), their own reverse proxy, a VPN, or a LAN. It states what the app
defends against and what it does not, which proxy setting fits which network, and what was
checked and deliberately left alone.

## Threat model

**Scope.** One family per instance. There is no multi-tenant isolation, and an instance never
hosts two unrelated families.

**Assets**, most valuable first:
1. Entries and attachments: the memories, including private entries and drafts.
2. Session, claim, invite, reset and device tokens.
3. The Steward's password and email (the email is the reset channel).
4. People's emails and phone numbers.
5. Data-volume secrets: `link_secret`, the unsubscribe key, `setup_code`.

**Actors and what stops each one**

| Actor | Can | Stopped by |
|---|---|---|
| Internet stranger who knows every route from the public source | Reach the unauthenticated routes | Setup code ([First-run setup](#first-run-setup)), [rate limits](#rate-limits) keyed by proxy mode, one-outcome errors, help-contact gating ([What a stranger can learn](#what-a-stranger-can-learn-without-signing-in)), the [cross-site guard](#cross-site-requests), no dev routes in the prod profile ([Boot-time warnings](#boot-time-warnings-and-the-production-profile)) |
| Curious Viewer with a valid session | Read what is shared with them | The single visibility predicate, export scope and prompt redaction ([Checked and left alone](#checked-and-left-alone)) |
| Revoked or lost device | Replay an old session | Session revocation at the chokepoint, sync reach-change resync |
| Malicious import file | Escape or exhaust the importer | The reader's size, member and symlink rules, journal binding, re-sniffing |
| Sibling site on the same domain | Send same-site requests with the cookie | The `Sec-Fetch-Site` guard ([Cross-site requests](#cross-site-requests)) |
| Compromised dependency or action | Run code in build or CI | Lockfiles, digest and SHA pins, weekly audit, Dependabot |
| Someone on the network path | Read or alter traffic | TLS at the edge. Not covered on plain-HTTP LAN deployments; the app warns at boot |

**Trust boundaries.** The ingress (tunnel, proxy or direct, per `EVERTOLD_TRUSTED_PROXY`);
the session cookie; the Steward role; the data volume (disk and restic repository); the
transcriber token between two processes.

**Out of scope.** Host or container-runtime compromise; a malicious Steward (they administer
everything, and their export includes private entries by design, ARCHITECTURE §Export/Import);
a Journaler reading their own journal; physical access to an unlocked elder device; denial of
service beyond the in-process rate limits; side channels on shared hardware.

## Response headers: who sets what

| Header | Value | Set by |
|---|---|---|
| `X-Content-Type-Options` | `nosniff` | Backend (`SecurityHeadersMiddleware`) |
| `Referrer-Policy` | `no-referrer` | Backend |
| `Permissions-Policy` | `camera=(), microphone=(self), geolocation=(), interest-cohort=()` | Backend |
| `Strict-Transport-Security` | `max-age=<EVERTOLD_HSTS_MAX_AGE_SECONDS>; includeSubDomains` | Backend, only when `EVERTOLD_COOKIE_SECURE=1` and the max-age is non-zero |
| `Cache-Control: no-store` (on `/api/*` only) | every API response | Backend |
| `Content-Security-Policy` (`frame-ancestors`, `object-src`, `base-uri`, `form-action`) | see below | Backend |
| `Content-Security-Policy` (`default-src`, `script-src`, `style-src`, `img-src`, `font-src`, `connect-src`, `worker-src`, `manifest-src`) | see below, with per-build `sha256-` hashes | SvelteKit, via a `<meta http-equiv="Content-Security-Policy">` tag baked into `index.html` at build time |
| `Content-Security-Policy` (sandbox, `default-src 'none'`) on `/api/attachments/*/blob` | `ATTACHMENT_CSP`, enforced even in report-only mode | Backend (the blob route itself; wins over the middleware's `setdefault`) |

## Split CSP: why header and meta directives must not overlap

Browsers enforce every `Content-Security-Policy` a page receives — one from the response
header, one from the `<meta>` tag — as an **intersection**, not a replacement. A directive
present in either one restricts the page; a directive present in both must be satisfied by
both values simultaneously.

SvelteKit's build (`frontend/vite.config.ts`, the `csp` block passed to `sveltekit({...})`)
is the only thing that knows the SHA-256 hash of its own inline bootstrap script, so it is
the only place `script-src` and `default-src` can correctly be set — a backend
`default-src 'self'` would block that inline script no matter what the `<meta>` policy
allows, and the SPA renders a blank page.

The backend (`backend/src/evertold/middleware/security_headers.py`) therefore only ever
sets directives the `<meta>` tag cannot express at all — `frame-ancestors` is ignored inside
`<meta>` by spec — plus ones that cannot conflict with the frontend's list (`object-src`,
`base-uri`, `form-action`).

**Rule: never add `default-src`, `script-src`, or `style-src` to the backend header.** If a
future page needs a new source, add it to the `csp.directives` block in
`frontend/vite.config.ts`, not to the backend middleware.

## The `EVERTOLD_TRUSTED_PROXY` contract

`backend/src/evertold/auth/ratelimit.py`'s `client_ip()` resolves the caller's address for
rate-limit bucketing (login attempts, claim attempts, unsubscribe attempts).

Three modes (legacy `0` = `off`, `1` = `cloudflare`). Every failure (missing header, too few
hops, a value that is not an IP address) falls back to the direct peer, which can be throttled
but not forged. There is no leftmost-hop fallback anywhere: the leftmost
`X-Forwarded-For` entry is whatever the caller sent. uvicorn runs with
`--no-proxy-headers --workers 1` (`scripts/entrypoint.sh`), so `client_ip()` is the only place a
proxy header is believed, and a stray `FORWARDED_ALLOW_IPS` or `WEB_CONCURRENCY` in the
environment cannot change that. One worker matters because the rate limiter and the scheduler
live in process memory: two workers would mean two limiters and every email job run twice.

- **`off` (default).** `request.client.host` is used directly. Correct for any deployment
  where the app is directly reachable — a forwarded-for header from an untrusted network
  would otherwise let any caller forge an address and walk past the rate limits entirely.
- **`cloudflare`.** Forced by `docker-compose.cloudflare.yml` (`EVERTOLD_INGRESS=cloudflare`;
  the app service's `environment:`, which outranks `.env`). `cloudflared` originates its connection to the Cloudflare edge
  outbound, so nothing can reach the app without passing through the edge that sets
  `CF-Connecting-IP`. Only that header is read; `X-Forwarded-For` is never consulted.
- **`forwarded`.** Behind your own reverse proxy (Caddy, nginx, Traefik, Tailscale Serve).
  Forced by `docker-compose.proxy.yml` and `docker-compose.tailscale.yml`. The latter also
  forces hops `1`: Tailscale Serve *replaces* `X-Forwarded-For` with the caller's address, so
  a forged chain never reaches the app.
  Trusts the Nth-from-right `X-Forwarded-For` entry, N = `EVERTOLD_TRUSTED_PROXY_HOPS`
  (proxies you run). A chain shorter than N, or a non-IP value, uses the direct peer.

`docker-compose.prod.yml` alone forces `off`; each ingress overlay then sets its own mode.

### Deployment shapes

| Shape | `EVERTOLD_COOKIE_SECURE` | `EVERTOLD_TRUSTED_PROXY` | `…_HOPS` | Must also be true |
|---|---|---|---|---|
| Local development (`just dev-api`, compose override on 127.0.0.1) | `1` (browsers treat `localhost` as secure) | `off` | — | — |
| Plain-HTTP LAN (`http://192.168.x.y:8081`) | `0` (boot warns) | `off` | — | Trusted network only: cookies travel in clear |
| Cloudflare Tunnel (`EVERTOLD_INGRESS=cloudflare`, NAS or VPS) | forced `1` | forced `cloudflare` | — | No published port: the override file is not loaded |
| Your own TLS reverse proxy (`EVERTOLD_INGRESS=proxy`; Caddy, nginx, Traefik) | forced `1` | forced `forwarded` | number of proxies you run (usually `1`; `2` if a CDN sits in front of yours) | The app port is published on `127.0.0.1` only (the overlay does this), so the proxy must run on the same machine |
| Tailscale, tailnet only (`http://host:port` over WireGuard) | `0` | `off` | — | — |
| Tailscale Funnel (`EVERTOLD_INGRESS=tailscale`, https) | forced `1` | forced `forwarded` | forced `1` | No published port |

**Mode `off` behind a proxy** puts every visitor in one bucket (the proxy's address), so a
stranger can burn the shared login limit and lock the family out.

**Any trusting mode on a directly reachable port** lets a caller set `CF-Connecting-IP` or
`X-Forwarded-For` themselves, and the app believes it: every per-client rate limit becomes a
self-service bypass. Turn a trusting mode on only when the proxy is provably the sole ingress.

## Request body ceilings

Two limits, enforced by `backend/src/evertold/middleware/body_limit.py` before a route
runs:

| Setting | Default | Applies to |
|---|---|---|
| `EVERTOLD_MAX_REQUEST_BYTES` | 1 MiB | Everything except the path below |
| `EVERTOLD_MAX_UPLOAD_BYTES` | 100 MiB | Paths under `/api/admin/import` (the archive upload) |

Both are checked against a declared `Content-Length` up front, and again as the body
streams in — a chunked request declares no `Content-Length` at all, so only the streaming
check catches it. A caller over the limit gets `413` with plain-language copy; a malformed
`Content-Length` gets `400`.

## Rate limits

| Route group | Limit | Window | Bucket key | Setting |
|---|---|---|---|---|
| Login | `EVERTOLD_LOGIN_ATTEMPTS_PER_HOUR` (default 10) | 1 hour | Client address | `login_attempts_per_hour` |
| Re-auth (a Steward's email change on `PATCH /api/auth/me`) | `EVERTOLD_LOGIN_ATTEMPTS_PER_HOUR` (default 10) | 1 hour | Client address, own `reauth` bucket | `login_attempts_per_hour` |
| Bootstrap/claim | `EVERTOLD_CLAIM_ATTEMPTS_PER_HOUR` (default 10) | 1 hour | Client address | `claim_attempts_per_hour` |
| Unsubscribe | `EVERTOLD_UNSUBSCRIBE_ATTEMPTS_PER_HOUR` (default 30) | 1 hour | Client address | `unsubscribe_attempts_per_hour` |
| Password reset (`/api/auth/forgot`, `/api/auth/reset`) | `EVERTOLD_PASSWORD_RESET_ATTEMPTS_PER_HOUR` (default 10) | 1 hour | Client address | `password_reset_attempts_per_hour` |
| Attachment uploads | `EVERTOLD_ATTACHMENT_UPLOADS_PER_HOUR` (default 200) | 1 hour | Device session | `attachment_uploads_per_hour` |
| Transcriber bad tokens (see § Transcriber token) | 20 failures (fixed, `_AUTH_FAILURES` in `api/transcriber.py`) | 1 hour | Client address | none |
| Sync (`/api/sync/pull`, `/api/sync/push`) | `EVERTOLD_SYNC_ATTEMPTS_PER_MINUTE` (default 120) | 1 minute | Device session, falling back to client address | `sync_attempts_per_minute` |
| Search (`/api/search`) | `EVERTOLD_SEARCH_ATTEMPTS_PER_MINUTE` (default 60) | 1 minute | Device session, falling back to client address | `search_attempts_per_minute` |

Sync and search bucket by device-session id rather than address: both routes are already
authenticated, so a stable per-caller identity exists, and bucketing by address would let one
household behind a single NAT throttle itself. The address fallback only ever applies to an
unauthenticated caller and exists so omitting a session can never be used to bypass the limit.
All limits are generous — the point is a ceiling on abuse, not a quota a normal device could
hit through ordinary use.

Three refinements. Each bucket remembers its own window, so a burst of 1-minute sync buckets
cannot sweep the 1-hour login buckets. IPv6 addresses bucket by their /64 (IPv4-mapped
addresses by the IPv4), so one network cannot mint unlimited buckets. And login has a second,
per-account bucket (`EVERTOLD_LOGIN_FAILURES_PER_ACCOUNT_PER_HOUR`, default 20) keyed on the
submitted Steward name from every address combined: it counts wrong passwords only, so the
real Steward's correct password never adds to it. If an attacker exhausts it, `/forgot` →
`/reset` still signs the Steward in through separate buckets. Unknown names get buckets too,
so a 429 reveals nothing about whether the name exists.

## The unsubscribe token

Every other token in this app (session, claim, invite) is random and stored as a hash
(`auth/tokens.py::hash_token`); the login-free unsubscribe link cannot use that shape
without breaking, since a hashed *random* token could never be re-emitted and the link has
to keep working in an email opened weeks later. Instead it is **derived**:
`HMAC-SHA256(<data-volume secret>, person.id)` (`mail/prefs.py::derive_unsubscribe_token`,
key in `mail/secret.py`), so the same raw token is reproducible forever from the id alone —
and only `sha256(raw)` (`Person.unsubscribe_token_hash`) is ever stored, like every other
token. The raw token rides in the URL **fragment**
(`mail/links.py::unsubscribe_url`), so it never reaches an access log, a proxy log, or a
`Referer` header. Even a full database leak hands over no usable credential, and even the
token itself can only ever set one of `Person`'s four notification booleans to `False` — a
capability strictly weaker than what its owner already has.

## Transcriber token

The voice-transcription worker authenticates with `EVERTOLD_TRANSCRIBER_TOKEN`, an
**environment-held machine credential** — a deliberate deviation from the DB-hashed tokens used
for sessions and invites. It is a single shared secret between two processes the Steward
deploys together, not a per-person grant, so there is nothing to issue, list or revoke in the UI;
the Steward's off switch and an unset token both make the API answer 404. Bad tokens are
rate-limited per IP. Rotation: change the value in `.env` on the app and on the worker, then
restart both. See `docs/ops/TRANSCRIPTION.md`.

On a home PC the token is a file (`token.txt`) in the signed-in user's local profile, readable by
that user and by administrators. It is never in the scheduled task, a flag or the log. Rotation
there is `scripts/transcriber-pc.ps1 -Setup`.

## Emailed links

Claim, invite and password-reset links sent by email are **derived, never stored**. A link
minted for email (`auth/links.py::issue_link(..., emailable=True)`) has the raw token
`base64url(HMAC-SHA256(link_secret, "evertold-link-v1:" + token_id))`
(`derive_link_token`, key in `auth/link_secret.py`); the database keeps only `sha256(raw)` as
for every link, and the `email_job` payload keeps only `link_token_id`. At send time
`deliverable_link_url` re-derives the token, checks it hashes to the stored value, and builds
the URL; a used, expired, re-issued or unrecoverable link suppresses the mail instead of
sending a dead URL. Links shown on screen (re-issue, demo seed) stay random.

- **A database-only copy** (Litestream replica, checkpoint, pre-migration copy) yields
  nothing: no raw token, and no key to derive one.
- **A copy of the whole data volume** (database plus `link_secret`) can derive any *unused*
  emailed link — the same exposure the unsubscribe key accepts. restic snapshots are
  encrypted client-side.

**SMTP certificate verification.** `mail/transport.py` verifies the relay's certificate chain
and hostname against the system CA store on both STARTTLS and implicit TLS. The relay must
present a publicly valid certificate for `EVERTOLD_SMTP_HOST`; a private-CA relay is not
supported for now.

## Cross-site requests

Session cookies are `SameSite=Lax`, which stops a page on another *site* from sending them on
a POST. It does not stop a sibling subdomain: `evil.example.com` and `evertold.example.com`
are "same-site", so a page there could POST `multipart/form-data` (attachment upload, import)
with the cookie attached. `genekit.same_origin`, wired in `main.py`, closes that: an unsafe
method (anything but GET, HEAD, OPTIONS) on `/api/*` whose `Sec-Fetch-Site` is `cross-site` or
`same-site` is refused with 403. `same-origin` and `none` pass. When `Sec-Fetch-Site` is missing
but `Origin` is present (an older browser, or plain HTTP on the LAN), `Origin` must match `Host`,
so a reverse proxy should pass `Host` through unchanged. A request with neither header passes:
every current browser sends at least one, so absence means a non-browser client (curl, the
transcriber worker), which holds no ambient cookie to abuse. New unsafe `/api` routes are
covered automatically.

## What a stranger can learn without signing in

- `/api/health`: status, version and schema revision. The version is public via the About
  screen anyway (`/api/about`, below).
- `/api/about`: name, version, licence and the configured source URL — the AGPL source offer, public on purpose.
- `/api/auth/status`: whether setup is complete.
- `/api/auth/help-contact`: the Steward's name, plus the phone only for a browser that has
  held a session here.
- A failed `/api/auth/claim`: the Steward's name (see the accepted list below).
- No OpenAPI, Swagger or ReDoc routes are mounted.

Any new public route must be added to this list.

## Boot-time warnings and the production profile

`Settings.insecure_setting_warnings()` (`config.py`) logs one WARNING per weakening setting at
every boot, in any mode. Its seven conditions: `EVERTOLD_DEV_SEED`, `EVERTOLD_DEV_MAILBOX`,
`EVERTOLD_DEV_MAILBOX_API`, `EVERTOLD_DEV_SEED_API`, `EVERTOLD_CSP_REPORT_ONLY`,
`EVERTOLD_COOKIE_SECURE=0`, and a placeholder `EVERTOLD_PUBLIC_BASE_URL` while SMTP is
configured. Separately, `_dev_surfaces_refused_in_production` refuses to boot when
`EVERTOLD_COOKIE_SECURE=1` and a dev seed or dev API flag is on.

`docker-compose.prod.yml` forces, through the app service's `environment:` (which outranks
`.env`): `EVERTOLD_TRUSTED_PROXY=off`, `EVERTOLD_COOKIE_SECURE=1`,
`EVERTOLD_CSP_REPORT_ONLY=0`, and the four dev flags off. The chosen ingress overlay
(`docker-compose.cloudflare.yml`, `.tailscale.yml` or `.proxy.yml`) then forces the trust mode
for its route. A `.env` copied from a dev box cannot weaken that stack.

## A Steward's email

A Steward's email is where `/forgot` sends the password-reset link, so whoever controls it can
take the account. Changing it therefore needs the current password: `PATCH /api/auth/me`
checks `current_password` (`api/auth.py::patch_me`) and answers 403 on a mismatch. The check
counts into its own `reauth` rate-limit bucket, so a stolen session cannot brute-force the
password through this route, and a Steward fumbling Settings cannot lock themselves out of
login. Re-sending the unchanged address and phone edits need no password; non-Stewards have
no password and are unaffected. The admin contact patch (`PATCH /api/admin/people/{id}/contact`)
refuses to change any Steward's email, the caller's own included, with a 409 pointing at
their Settings, so there is one password prompt, not two. Mailing a notice to the old address
was rejected: it warns but does not prevent.

## First-run setup

Threat: `cloudflared` publishes the hostname as soon as the app is healthy, and
`/api/auth/status` says `setup_complete: false`, so before setup the first stranger to POST
`/api/auth/bootstrap` would become the Steward. Mechanism: bootstrap needs a setup code
(`auth/setup_code.py`) — `EVERTOLD_SETUP_CODE` if set, otherwise `XXXX-XXXX-XXXX` minted into
`data/setup_code` and logged at WARNING on every boot until a Steward exists
(`docker compose logs app`). Matching ignores case, spaces and hyphens. Order: rate limit, `409`
if already set up, then `403` on a wrong code, so a finished instance never reveals whether a
code was right. An operator-chosen `EVERTOLD_SETUP_CODE` must have at least 12 letters or
digits; shorter codes are refused at boot, and a code made only of separators counts as unset.
The code is not deleted afterwards: it is useless once a Steward exists, and
deleting it would add a write path. Holding `cloudflared` back until setup was rejected —
compose cannot depend on application state.

## Logging

`backend/src/evertold/logging_config.py` installs one `dictConfig` for the whole process,
first thing in `create_app()`, via `EVERTOLD_LOG_LEVEL` (default `INFO`; an unrecognised value
fails at boot rather than silently disabling logging).

- **What is redacted.** A `RedactingFilter` runs on every handler and rewrites any
  `token=`/`secret=`/`password=`/`authorization=`-shaped substring (whichever quoting style
  produced it) to `[redacted]`, in any log message from any logger.
- **Access-log query strings are dropped wholesale.** Rather than pattern-matching secrets out
  of `uvicorn.access` records, the filter strips the entire query string from the logged
  request line (`/join?token=abc123` becomes `/join?[redacted]`). This was a deliberate choice
  over redacting just the token: the only query strings this app ever uses are the claim/
  invite/unsubscribe token links and search terms, and neither belongs in a log file — a
  redaction regex that misses a parameter name added next year fails silently, whereas
  dropping the whole query cannot.
- **Two log sinks.** The Docker json-file driver (`docker-compose.prod.yml`,
  `logging.options.max-size`) is what `docker compose logs` shows and rotates independently of
  the app; `data/logs/evertold.log` is a `RotatingFileHandler` (10 MiB × 5 backups) that
  survives a container recreate since it lives on the data volume.
- Entry bodies are never logged by any code path — nothing in the app has a reason to log a
  family's memories, and the redaction filter exists only to catch tokens, not content.

## The app runs unprivileged

The `app` container's process runs as uid/gid 10001 (`evertold`), never root, so a
code-execution bug in the app is not root over the family's database and attachments.
The `evertold` user is created inside the image (`Dockerfile`); the host needs no matching
account. `scripts/entrypoint.sh` starts as root only to `chown` anything in `/data`
not already owned by 10001 (a cheap scan on a normal boot), then drops privileges with
`setpriv --no-new-privs` before migrations or uvicorn run. The uid is the contract: changing
it means a one-time chown of every deployed `./data`, which the next start does by itself.

**On the host, `./data` is owned by uid 10001**, which usually maps to no host user (`ls -l`
shows the bare number; a NAS file browser may show an unknown owner). Your own login may then
be unable to read or delete it without `sudo`, which is intended: back up with the restic
sidecar (`docs/ops/BACKUPS.md`), not by copying files as your user. If a host account already
has uid 10001, that account owns the data files; pick a host where it does not, or restrict
that account.

The Litestream and backup sidecars stay root. Root can read and write 10001's files, and
SQLite running as root gives any `-wal`/`-shm` it creates the database file's owner. The
chown repair on start covers anything root-run restores leave behind.

**Ad-hoc commands in the app container need `-u evertold`** (`docker compose exec -T -u
evertold app python -m ...`). A bare `exec` runs as root and creates root-owned files in
`/data`. The read-only health probes are exempt. `test_no_root_exec_of_app_python_in_scripts`
pins this for `scripts/` and `docs/ops/`.

## Checked and left alone

Every route and workflow was reviewed with a stranger's deployment in mind (last full review
2026-12). Controls that needed changes are described in their own sections; these were checked
and found sound, so a future review can start from here.

- **Tokens.** Session, claim, invite and reset tokens are stored as `sha256` only
  (`auth/tokens.py`). Claim and invite are single-use; re-issue burns the old token; a reset
  burns every purpose. Python equality checks use `hmac.compare_digest` (setup code,
  transcriber). Claim errors are one outcome for unknown, used and expired. Passwords: argon2,
  12-character minimum.
- **Setup code.** Minted as 12 characters from a 31-symbol alphabet (about 2^59). Bootstrap
  checks the rate limit, then 409, then 403.
- **Visibility.** One predicate, `journals/visibility.py`, with no Steward branch, used by
  search, sync, export, attachments, reactions, notifications, mail and prompts. Covered by
  per-path tests and `test_visibility_property.py`.
- **Attachments.** Magic-byte sniffing against an allowlist (no SVG or HTML), a sandboxed CSP
  on the blob route, `octet-stream` plus `attachment` for anything off the list, ids as
  filenames, `max_attachment_bytes`.
- **Import.** The reader never extracts by member name and enforces both declared and
  streamed size budgets. `tests/test_import_reader.py` covers traversal (POSIX and Windows),
  symlinks, a zip bomb and journal binding.
- **Emailed links** are built from `EVERTOLD_PUBLIC_BASE_URL`, never the `Host` header
  (`auth/links.py`), so host-header injection has nothing to inject into.
- **SSRF.** The only outbound connection is SMTP to an operator-set host; no URL-shaped
  setting is editable from the UI.
- **Transcriber token.** At least 32 characters, `compare_digest`, failures rate-limited,
  404 when the feature is off.
- **Supply chain.** `pip-audit --strict` and `npm audit --audit-level=high` (`justfile`
  `audit`, weekly `audit.yml`); `uv sync --frozen`/`--locked` and `npm ci` everywhere; genekit
  pinned by commit in `backend/uv.lock`; every `FROM` is digest-pinned and every `uses:` and
  compose sidecar image is SHA- or digest-pinned.
- **CI.** No `pull_request_target`; workflows default to read-only permissions (only the
  Dependabot auto-merge job elevates, and it is fork-gated, see the comment in
  `.github/workflows/dependabot-auto-merge.yml`); e2e runs on schedule
  and dispatch only, never on fork PRs; cache writes from a PR are scoped to that PR's ref.

## Accepted advisories

| Advisory | Package | Why it's accepted | Reviewed |
|---|---|---|---|
| `GHSA-pxg6-pf52-xh8x` | `cookie` (transitive via `@sveltejs/kit` → `@sveltejs/adapter-static`) | Low severity; `@sveltejs/kit` is a `devDependency` (`frontend/package.json`) — build-time only, since `adapter-static` ships a static SPA with no SvelteKit server at runtime, so the affected `cookie` parsing/serialization code never executes in the deployed app. The only fix path is `npm audit fix --force`, which downgrades `@sveltejs/kit` to `0.0.30` (pre-1.0) — not a real fix. Re-check on the next routine `@sveltejs/kit` bump. | 2026-08-07 |

## What is deliberately not done

- No WAF or fail2ban-style IP banning — the in-process rate limiter is the only defense against
  abusive traffic volume.
- No Cloudflare Access (SSO/identity gate) on family-facing paths — the claim/invite/login flow
  is the app's own auth boundary.
- No per-entry encryption at rest — the disk (and the restic backup repository) are the trust
  boundary, matching a self-hosted single-family NAS deployment.
- **`X-Frame-Options`.** Not set, and that is the decision, not an oversight.
  `frame-ancestors 'none'` in the CSP above supersedes it in every browser capable of
  running the SvelteKit ES2020 bundle this app ships. Setting both would mean two places
  to keep in sync for zero additional coverage. A scanner that flags its absence is
  flagging a browser generation this app never supported.
- **`Cache-Control` on the SPA shell and its assets.** Only `/api/*` gets `no-store`.
  `index.html` and the content-hashed `_app/immutable/` bundles are public and *should*
  cache; `no-store` on them would re-download the whole app on every navigation, which on
  an elder's slow connection is exactly the wrong trade (docs/UX-PRINCIPLES.md).
- **The rate limiter lives in process memory** and resets on restart. uvicorn runs one worker
  on purpose, so there is one copy.
- **Cheap public reads are unthrottled** (`/api/health`, `/api/auth/status`,
  `/api/auth/help-contact`). This follows the no-WAF stance above.
- **The claim page names the Steward** (name only, no phone) for any token string. That keeps
  the one-outcome rule: unknown, used and expired tokens look identical. A first name is
  low-value, and the elder holding a dead link needs it.
- **`/api/health` reports the version.** The About screen makes it public by design (AGPL).
- **e2e Playwright artifacts** can hold session cookies for throwaway localhost instances.
  Those instances no longer exist when an artifact is downloadable.
- **No `osv-scanner`.** `pip-audit` already reads the full `uv export`, which includes
  genekit's transitive dependencies, and `npm audit` reads `package-lock.json`. osv-scanner
  would query the same OSV data for the same two lockfiles.
- **Transcriber routes are reachable through public ingress.** A remote worker on another
  machine is a supported shape (`docs/ops/TRANSCRIPTION.md`); the routes are gated by a token
  of at least 32 characters, fail-limited per address, and answer 404 when the feature is off.

## Debugging a CSP violation

1. Set `EVERTOLD_CSP_REPORT_ONLY=1` and redeploy. The backend header becomes
   `Content-Security-Policy-Report-Only`, which logs violations in the browser console
   without blocking anything.
2. Open the app, reproduce the page that broke, and read the console — Chrome and Firefox
   both name the exact directive and blocked resource.
3. If the violation is about a script or style source, fix it in `frontend/vite.config.ts`'s
   `csp.directives` and rebuild — a hash or origin only SvelteKit's build can add.
4. If it is about `frame-ancestors`, `object-src`, `base-uri`, or `form-action`, fix it in
   `backend/src/evertold/middleware/security_headers.py`.
5. Set `EVERTOLD_CSP_REPORT_ONLY` back to `0` (or unset it) before shipping — report-only is
   a debugging mode, never the production value.
