## Phase Context
Phase 1 of 3. Strategy, findings table and decisions:
`plans/re-audit-security-new-audience/strategy-re-audit-security-new-audience.md`. This phase
fixes S1–S4, everything about **who the app believes a request came from** and what the
production compose profile guarantees. Nothing before it in this strategy. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` and it resumes
from its checkpoint.

# Plan: Ingress trust & prod-profile hardening

## Context
`client_ip()` treats `EVERTOLD_TRUSTED_PROXY=1` as "believe `CF-Connecting-IP`, else the
leftmost `X-Forwarded-For`". That is safe only under the Cloudflare Tunnel. A stranger behind
Caddy, nginx, Traefik or Tailscale who turns it on gives every caller a rate-limit bypass on
login, claim and bootstrap. One who leaves it off has all visitors share a single bucket, so
anyone can lock the family out. uvicorn's own proxy-header handling and `WEB_CONCURRENCY`
also change behaviour from the environment, without being asked. Dev surfaces are policed
only when cookies are Secure, so a plain-HTTP LAN deployment is never warned. After this
phase, each deployment shape has one correct, non-forgeable setting, and the production
profile is correct whatever `.env` says.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Current proxy logic | `backend/src/evertold/auth/ratelimit.py:106-128` (`client_ip`), constants `_CF_CLIENT_IP_HEADER`, `_FORWARDED_FOR_HEADER`, `_UNKNOWN_CLIENT` at the top of the module |
| Settings | `backend/src/evertold/config.py` (`trusted_proxy: bool` at :103; `_dev_surfaces_refused_in_production` at :305; before-validator pattern at :283) |
| Dev-router warnings to replace | `backend/src/evertold/main.py:331-346` |
| uvicorn launch | `scripts/entrypoint.sh:31` |
| Prod env precedent (#40) | `docker-compose.prod.yml:32-35` |
| Compose test helpers | `backend/tests/test_ops_compose.py::_run_compose`, `token_env_file`, `test_prod_compose_forces_trusted_proxy` (:124) |
| Entrypoint test precedent | `backend/tests/test_ops_deploy_scripts.py::test_entrypoint_drops_privileges_before_running_python` (:853) |
| Existing client_ip tests | `backend/tests/test_security_headers.py:329-490` |
| Settings tests | `backend/tests/test_config.py:351-375`, `backend/tests/test_env_example.py:30` |

## Approach
Turn the boolean into a three-mode `ProxyTrust` enum. Legacy `0`/`1` aliases keep every
existing `.env` and the prod compose working. Each mode trusts exactly one header shape:
`cloudflare` trusts `CF-Connecting-IP` only, and `forwarded` trusts the Nth-from-right
`X-Forwarded-For` hop. Every failure falls back to the direct peer, which can be throttled
but not spoofed. Pin uvicorn to `--no-proxy-headers --workers 1`, so `client_ip()` is the
only place that reads proxy headers and the in-process limiter and scheduler stay
single-process. The prod compose forces safe values through `environment:` and digest-pins
its sidecars. A pure `insecure_setting_warnings()` gives every deployment mode one loud boot
log. Two alternatives were rejected. Uvicorn's `--forwarded-allow-ips` would put trust in an
IP list that strangers cannot know for Docker bridge networks. A peer-IP allowlist adds
nothing, because the tunnel sidecar and a LAN attacker are both on private ranges.

## Implementation Steps
**Model profile:** 1 opus · 5 sonnet · 0 haiku

### Step 1 — `ProxyTrust` setting
**Model:** sonnet — enum plus before-validator, modelled on the file's existing validators.
`backend/src/evertold/config.py`:
- Add `from enum import StrEnum` and, above `Settings`:
  ```python
  class ProxyTrust(StrEnum):
      """Which upstream header, if any, names the real client (docs/ops/SECURITY.md)."""
      off = "off"
      cloudflare = "cloudflare"
      forwarded = "forwarded"

  _PROXY_TRUST_ALIASES = {"": "off", "0": "off", "false": "off", "no": "off",
                          "1": "cloudflare", "true": "cloudflare", "yes": "cloudflare"}
  ```
- Replace `trusted_proxy: bool = False` (:103) with `trusted_proxy: ProxyTrust = ProxyTrust.off`.
  Rewrite its comment to name the three modes and the BACKLOG #40 history. The legacy `1` means
  `cloudflare` because that was its only safe meaning.
- Add after it: `trusted_proxy_hops: int = Field(default=1, ge=1, le=5)` with a comment saying
  it counts proxies *you run* between the internet and the app, read from the right of
  `X-Forwarded-For`, and is used only in `forwarded` mode.
- Add a `mode="before"` field validator `_legacy_trusted_proxy_values` on `trusted_proxy`. If
  the value is a `str`, return `_PROXY_TRUST_ALIASES.get(value.strip().lower(), value.strip().lower())`.
  A bool maps `True → "cloudflare"` and `False → "off"`. Anything else is returned unchanged, so
  pydantic rejects an unknown string such as `caddy` at boot with the enum's allowed values.

### Step 2 — `client_ip()` per mode
**Model:** opus — security boundary; the fail direction is the whole point.
`backend/src/evertold/auth/ratelimit.py`, function `client_ip(request: Request) -> str` (:106-128).
Keep the signature and the lazy `from evertold.config import get_settings`, and also import
`ProxyTrust` there. Do not touch `_bucket_address`, `client_bucket` or the limiter.
New body:
```python
settings = get_settings()
direct = request.client.host if request.client is not None else ""
fallback = direct or _UNKNOWN_CLIENT
mode = settings.trusted_proxy
if mode is ProxyTrust.off:
    return fallback
if mode is ProxyTrust.cloudflare:
    claimed = request.headers.get(_CF_CLIENT_IP_HEADER, "")
else:  # forwarded
    hops = [part.strip() for part in request.headers.get(_FORWARDED_FOR_HEADER, "").split(",")]
    hops = [hop for hop in hops if hop]
    n = settings.trusted_proxy_hops
    claimed = hops[-n] if len(hops) >= n else ""
return _valid_address(claimed) or fallback
```
Add a private helper `_valid_address(value: str) -> str | None`. It strips the value and
returns it if `ipaddress.ip_address(value)` parses (`ipaddress` is already imported), else
`None`. Invariants to keep, and to state in the rewritten docstring:
- **No leftmost-hop fallback anywhere.** In `cloudflare` mode a missing or empty
  `CF-Connecting-IP` falls back to the direct peer and never reads `X-Forwarded-For`.
- `forwarded` reads from the **right**. With `hops=1` the entry is the one the nearest
  proxy appended. With fewer entries than `hops`, the chain did not pass through all your
  proxies, so use the direct peer.
- A claimed value that is not an IP address (garbage, `host:port`, the empty string) uses
  the direct peer. This bounds bucket-key cardinality to real addresses.
- Every failure goes to `direct or "unknown"`, which is throttleable and not forgeable.
Update the module docstring line that describes the trusted-proxy behaviour to point at
`docs/ops/SECURITY.md` § The `EVERTOLD_TRUSTED_PROXY` contract.

### Step 3 — One boot-time list of insecure settings
**Model:** sonnet — pure method plus one call site.
`backend/src/evertold/config.py`:
- Add `from urllib.parse import urlsplit`. Add a `field_validator("public_base_url")` that
  refuses anything whose `urlsplit(value)` scheme is not `http`/`https` or that has no
  `netloc`. Message: `"EVERTOLD_PUBLIC_BASE_URL must be an absolute http(s) URL, e.g. https://evertold.example.org."`
  Before adding it, grep `backend/tests` and `frontend/e2e` for `EVERTOLD_PUBLIC_BASE_URL` to
  confirm no fixture uses another shape.
- Add the method `def insecure_setting_warnings(self) -> list[str]:` with docstring
  "Every setting that weakens a deployment, phrased for the operator. Logged at boot
  whatever the mode, because `_dev_surfaces_refused_in_production` only guards https
  deployments." Build it as a list comprehension over `(condition, message)` pairs, in this
  order:
  1. `self.dev_seed`: "EVERTOLD_DEV_SEED is on: a Steward session is seeded from EVERTOLD_DEV_SESSION_TOKEN."
  2. `self.dev_mailbox`: "EVERTOLD_DEV_MAILBOX is on: email is written to data/dev-mail instead of being sent."
  3. `self.dev_mailbox_api`: "EVERTOLD_DEV_MAILBOX_API is on: /api/dev/mailbox shows every emailed link to anyone, with no sign-in."
  4. `self.dev_seed_api`: "EVERTOLD_DEV_SEED_API is on: /api/dev/bulk-entries lets anyone write entries, with no sign-in."
  5. `self.csp_report_only`: "EVERTOLD_CSP_REPORT_ONLY is on: the Content-Security-Policy is reported, not enforced."
  6. `not self.cookie_secure`: "EVERTOLD_COOKIE_SECURE=0: sign-in cookies travel over plain http; anyone on the network path can copy them. Use only on a trusted LAN or for local development."
  7. `self.smtp_host is not None and _is_placeholder_host(self.public_base_url)`:
     "EVERTOLD_PUBLIC_BASE_URL is still a placeholder ({url}): emailed links will not reach this instance."
  Add module-level `_is_placeholder_host(url: str) -> bool`. It is true when
  `urlsplit(url).hostname` is `localhost`, `127.0.0.1`, `::1`, `example.com`, or ends with
  `.example.com`.
`backend/src/evertold/main.py` `create_app()`: right after `configure_logging(...)` add
`for warning in settings.insecure_setting_warnings(): logger.warning("%s", warning)`.
Delete the two `logger.warning(...)` lines inside the `dev_mailbox_api` / `dev_seed_api`
blocks (:336, :344), which are now covered by items 3–4. Leave the router mounting unchanged.

### Step 4 — Pin uvicorn's process model and proxy handling
**Model:** sonnet — one line plus comment.
`scripts/entrypoint.sh:31` becomes
`exec uvicorn evertold.main:app --host 0.0.0.0 --port 8000 --no-proxy-headers --workers 1`
with a comment above it:
- `--no-proxy-headers`: `evertold/auth/ratelimit.py::client_ip` is the one place that decides
  whether a forwarded header is believed (`EVERTOLD_TRUSTED_PROXY`). Without the flag,
  uvicorn rewrites the client address itself whenever someone sets `FORWARDED_ALLOW_IPS`.
- `--workers 1`: explicit so `WEB_CONCURRENCY` cannot raise it. The rate limiter and the
  APScheduler jobs live in process memory, and two workers would mean two limiters and
  every email sent twice.
Keep the file LF-only.

### Step 5 — Production compose: forced safe values and digest-pinned sidecars
**Model:** sonnet — config edit plus a lookup command.
`docker-compose.prod.yml`, app service `environment:` (:32-35). Change
`EVERTOLD_TRUSTED_PROXY=1` to `EVERTOLD_TRUSTED_PROXY=cloudflare` and add:
```yaml
      # Forced, not defaulted: `environment:` outranks env_file, so a .env copied from a dev
      # box (or a stranger's guess) cannot weaken production (docs/ops/SECURITY.md).
      - EVERTOLD_COOKIE_SECURE=1
      - EVERTOLD_CSP_REPORT_ONLY=0
      - EVERTOLD_DEV_SEED=0
      - EVERTOLD_DEV_MAILBOX=0
      - EVERTOLD_DEV_MAILBOX_API=0
      - EVERTOLD_DEV_SEED_API=0
```
Digest-pin both sidecars. For each of `cloudflare/cloudflared:2026.11.2` (:65) and
`litestream/litestream:0.5.18` (:91), run `docker buildx imagetools inspect <image:tag>`. Take
the top-level `Digest:`, which is the multi-arch **index** digest and not a per-platform one,
because a VPS may be arm64. Write `image: <image:tag>@sha256:<digest>`, keeping the tag for
Dependabot's `docker-compose` ecosystem (`.github/dependabot.yml:78`). If Docker is
unavailable, stop and report. Do not invent a digest.
`.env.example` (:98-102 and :238): change the block to
```
# Whose word to take for the caller's address: off | cloudflare | forwarded.
# off: the app is reached directly (dev, plain LAN). cloudflare: the ONLY ingress is a
# Cloudflare Tunnel (docker-compose.prod.yml forces this). forwarded: behind your own
# reverse proxy (Caddy, nginx, Traefik, Tailscale Serve); see EVERTOLD_TRUSTED_PROXY_HOPS.
# Any value other than off on a directly published port is a rate-limit bypass
# (docs/ops/SECURITY.md).
EVERTOLD_TRUSTED_PROXY=off

# forwarded mode only: how many proxies YOU run between the internet and the app.
EVERTOLD_TRUSTED_PROXY_HOPS=1
```
Comments go above keys, never inline. Change :238 to
`# EVERTOLD_TRUSTED_PROXY is forced to cloudflare by docker-compose.prod.yml.` and the
`EVERTOLD_DEV_BIND` comment (:105) to "…only with EVERTOLD_TRUSTED_PROXY=off."
`docker-compose.override.yml:9`: change `=0` to `=off`.
`README.md:1205` env-table row: default `off`, values `off`/`cloudflare`/`forwarded`, link to
SECURITY.md. Add an `EVERTOLD_TRUSTED_PROXY_HOPS` row directly below it (optional, `1`,
"forwarded mode only").

### Step 6 — Tests
**Model:** sonnet — specified in the Tests table; moving existing tests needs care.
- Create `backend/tests/test_client_ip.py`. Move `test_security_headers.py`'s `client_ip` and
  `client_bucket` tests (:329-490, every `test_client_ip_*` plus
  `test_client_bucket_prefixes_the_resolved_ip` and `test_login_limit_is_per_forwarded_client`)
  into it, with their imports and helpers. Rewrite the ones whose meaning changed:
  `test_client_ip_falls_back_to_first_forwarded_hop`,
  `test_client_ip_strips_whitespace_around_first_forwarded_hop`,
  `test_client_ip_empty_forwarded_for_falls_back_to_direct` and
  `test_client_ip_handles_an_extremely_long_forged_chain` now exercise `forwarded` mode from
  the right. Add the rows in the Tests table. Keep pure `client_ip` cells on a hand-built
  `Request` (no `client` fixture). Only the login-limit test uses the app.
- `backend/tests/test_config.py:351-375`: the `trusted_proxy` parametrize rows become alias
  rows (`"1"`, `"true"` → `ProxyTrust.cloudflare`; `"0"`, `"false"`, `""` → `ProxyTrust.off`;
  `"forwarded"` → `ProxyTrust.forwarded`). The default test asserts `ProxyTrust.off`. Add the
  `insecure_setting_warnings` and `public_base_url` rows.
- `backend/tests/test_env_example.py:30-32`: expect `"off"`.
- `backend/tests/test_ops_compose.py`: rewrite `test_prod_compose_forces_trusted_proxy` into
  `test_prod_compose_forces_safe_values`. Its `.env` holds `EVERTOLD_TRUSTED_PROXY=0`,
  `EVERTOLD_COOKIE_SECURE=0`, all four dev flags `=1` and `EVERTOLD_CSP_REPORT_ONLY=1`; assert
  the merged app environment has the forced values. Add `test_prod_sidecar_images_are_digest_pinned`:
  every `image:` in `docker-compose.prod.yml` matches `^[^@\s]+:[^@\s]+@sha256:[0-9a-f]{64}$`.
- `backend/tests/test_ops_deploy_scripts.py`: add `test_entrypoint_pins_uvicorn_proxy_and_workers`,
  asserting the `exec uvicorn` line contains `--no-proxy-headers` and `--workers 1`.
- Grep `backend/tests` for other `EVERTOLD_TRUSTED_PROXY", "1"` setters
  (`test_links_steward_identity.py:221`, `test_ratelimit_sync_search.py:164`). They keep
  working through the alias, so leave them.

## Tests
Shared fixtures: `backend/tests/conftest.py` (settings cache clearing, `client`), `backend/tests/factories.py`.

| Test (file) | Setup | Expected |
|---|---|---|
| `test_off_ignores_every_header` (test_client_ip.py) | mode off; CF + XFF headers set; peer `10.0.0.9` | `10.0.0.9` |
| `test_cloudflare_takes_cf_connecting_ip` | mode cloudflare; CF `203.0.113.5` | `203.0.113.5` |
| `test_cloudflare_never_reads_forwarded_for` | mode cloudflare; no CF; XFF `198.51.100.7` | direct peer |
| `test_cloudflare_garbage_header_falls_back_to_direct` | CF `not-an-ip` / `203.0.113.5:443` | direct peer |
| `test_forwarded_takes_rightmost_hop` | mode forwarded, hops 1; XFF `6.6.6.6, 203.0.113.5` | `203.0.113.5` (the forged leftmost value is ignored) |
| `test_forwarded_two_hops` | hops 2; XFF `6.6.6.6, 203.0.113.5, 10.0.0.2` | `203.0.113.5` |
| `test_forwarded_too_few_hops_uses_direct` | hops 2; XFF `203.0.113.5` | direct peer |
| `test_forwarded_ignores_cf_header` | mode forwarded; CF `6.6.6.6`; XFF `203.0.113.5` | `203.0.113.5` |
| `test_forwarded_ipv6_hop` | XFF `2001:db8::1` | `2001:db8::1` |
| `test_forwarded_long_forged_chain` | 10 000 forged entries + real rightmost | rightmost, under 50 ms |
| `test_missing_transport_client_any_mode` | `request.client=None`, no headers, parametrize modes | `"unknown"` |
| `test_login_limit_is_per_forwarded_client` (moved) | app, mode forwarded; 11 logins from XFF A, then 1 from XFF B | A gets 429, B does not |
| `test_trusted_proxy_aliases` (test_config.py) | env `1`/`true`/`0`/`false`/`""`/`forwarded` | enum values as listed in Step 6 |
| `test_trusted_proxy_unknown_value_refused` | env `caddy` | `ValidationError` |
| `test_trusted_proxy_hops_bounds` | `0`, `6` | `ValidationError`; `1`, `5` accepted |
| `test_public_base_url_must_be_absolute_http` | `ftp://x`, `evertold.example.org`, `https://` | `ValidationError`; `http://192.168.1.5:8081` accepted |
| `test_insecure_setting_warnings_default_is_empty` | defaults (cookie_secure on, no SMTP) | `[]` |
| `test_insecure_setting_warnings_each_flag` | parametrize each of the 7 conditions alone | exactly one message, naming its env var |
| `test_insecure_warnings_logged_at_boot` | `create_app()` with `EVERTOLD_COOKIE_SECURE=0`, caplog | one WARNING record containing `EVERTOLD_COOKIE_SECURE=0` |
| `test_prod_compose_forces_safe_values` (test_ops_compose.py) | hostile `.env` as in Step 6 | forced values in the merged config |
| `test_prod_sidecar_images_are_digest_pinned` | read the file | every `image:` matches the pinned regex |
| `test_entrypoint_pins_uvicorn_proxy_and_workers` (test_ops_deploy_scripts.py) | read `scripts/entrypoint.sh` | both flags on the `exec uvicorn` line |

## Verification
- `just check-fast`
- `just test-api-ops` (this phase changes `docker-compose*.yml` and `scripts/`)
- `just compose-check`
- Smoke: write a throwaway `.env` copy containing `EVERTOLD_DEV_SEED_API=1` and
  `EVERTOLD_TRUSTED_PROXY=0`. Run `docker compose -f docker-compose.yml -f docker-compose.prod.yml config`
  and check that the app's environment shows `EVERTOLD_DEV_SEED_API=0` and
  `EVERTOLD_TRUSTED_PROXY=cloudflare`, and that both sidecar `image:` lines carry `@sha256:`.
  Restore the real `.env` afterwards (or use `--env-file` on the copy and leave `.env` alone).
- Smoke: `EVERTOLD_COOKIE_SECURE=0 just dev-api` prints a WARNING naming
  `EVERTOLD_COOKIE_SECURE=0` at startup (alongside the usual setup-code WARNING on a fresh
  data dir).
