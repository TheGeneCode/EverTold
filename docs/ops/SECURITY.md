# Edge security: headers, CSP, and the tunnel trust boundary

This is the reference for what protects Evertold once it's reachable from the public
internet through the Cloudflare Tunnel (see `docs/ops/DEPLOY.md`). It covers three things
that only make sense together: the response headers, the split CSP, and which client-IP
header the app is allowed to believe.

## Response headers: who sets what

| Header | Value | Set by |
|---|---|---|
| `X-Content-Type-Options` | `nosniff` | Backend (`SecurityHeadersMiddleware`) |
| `Referrer-Policy` | `no-referrer` | Backend |
| `Permissions-Policy` | `camera=(), microphone=(), geolocation=(), interest-cohort=()` | Backend |
| `Strict-Transport-Security` | `max-age=<EVERTOLD_HSTS_MAX_AGE_SECONDS>; includeSubDomains` | Backend, only when `EVERTOLD_COOKIE_SECURE=1` and the max-age is non-zero |
| `Content-Security-Policy` (`frame-ancestors`, `object-src`, `base-uri`, `form-action`) | see below | Backend |
| `Content-Security-Policy` (`default-src`, `script-src`, `style-src`, `img-src`, `font-src`, `connect-src`, `worker-src`, `manifest-src`) | see below, with per-build `sha256-` hashes | SvelteKit, via a `<meta http-equiv="Content-Security-Policy">` tag baked into `index.html` at build time |

## Why the CSP is split, and why the split must stay disjoint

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

- **Off (default).** `request.client.host` is used directly. Correct for any deployment
  where the app is directly reachable — a forwarded-for header from an untrusted network
  would otherwise let any caller forge an address and walk past the rate limits entirely.
- **On.** Only ever set in `docker-compose.prod.yml`'s tunnel-only production block. `cloudflared`
  originates its connection to the Cloudflare edge outbound, so nothing can reach the app
  without passing through the edge that sets `CF-Connecting-IP` — that header wins.
  `X-Forwarded-For`'s leftmost hop is the fallback if `CF-Connecting-IP` is absent.

**What breaks if this is on while a port is published:** if the app (or the `cloudflared`
sidecar) is ever reachable directly — a published port, a LAN route that bypasses the
tunnel — a caller can set `CF-Connecting-IP` or `X-Forwarded-For` themselves and the app
will believe it, turning every per-client rate limit into a self-service bypass. Only turn
this on when the tunnel is provably the sole ingress.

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
