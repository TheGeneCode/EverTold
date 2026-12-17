## Phase Context
Phase 2 of 3. Strategy, findings table and decisions:
`plans/re-audit-security-new-audience/strategy-re-audit-security-new-audience.md`. Phase 1
made the ingress trust explicit (`ProxyTrust` in `config.py`, `client_ip()` per mode,
`Settings.insecure_setting_warnings()` logged in `create_app()`, forced-safe prod compose).
This phase fixes S5–S8, four small leaks that matter once strangers can find an instance and
read every route. Run after `re-audit-security-new-audience-phase-01.md` is complete and
green. Sized for one `/implement-plan` session; if interrupted, re-run
`/implement-plan <this file>` and it resumes from its checkpoint.

# Plan: Exposed-surface fixes

## Context
Four routes or defaults give a stranger more than they should get. The public
`/api/auth/help-contact` returns the Steward's phone number. FastAPI's `/docs` pulls Swagger
UI from a CDN. An operator-chosen setup code can be four characters long. Cross-site
requests from a sibling subdomain are guarded only by `SameSite=Lax`, which treats that
subdomain as same-site. After this phase, a stranger learns at most the Steward's first name,
a weak setup code cannot boot, and the API refuses state changes that a browser marks as
coming from another site.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Help-contact route | `backend/src/evertold/api/auth.py:390-404` (`help_contact`), schema `backend/src/evertold/api/schemas/auth.py:118` (`HelpContactOut`; `phone: str \| None` already) |
| Name + phone source | `backend/src/evertold/people/service.py::help_contact` (unchanged) |
| Cookie → session lookup pattern | `backend/src/evertold/auth/deps.py:46-91` (`resolve_current_person`), `evertold.auth.tokens.hash_token` |
| `DeviceSession.token_hash`, `.device_key_hash` | `backend/src/evertold/models/people.py:102-121` |
| Cookie names | `get_settings().session_cookie_name`, `.device_cookie_name` |
| Setup code | `backend/src/evertold/auth/setup_code.py` (`normalise`, `_env_code`), `config.py::setup_code` + `_blank_setup_code_is_unset` |
| App construction | `backend/src/evertold/main.py:316-330` (`FastAPI(...)`, middleware order comment) |
| Pure-ASGI middleware shape | `backend/src/evertold/middleware/body_limit.py` (JSON refusal via `JSONResponse(...)(scope, receive, send)`) |
| API path test | `backend/src/evertold/http_paths.py::is_api_path(requested: str) -> bool` |
| Frontend already tolerates no phone | `frontend/src/routes/needs-link/+page.svelte:32` (`{#if help.phone}`) |
| Test helpers | `backend/tests/factories.py::steward_client`, `login_as`, `SETUP_CODE`; `backend/tests/test_setup_code.py` |

## Approach
The phone is gated on a browser the instance has met before: any `DeviceSession` row
matches its session cookie or device cookie. The match counts even when the row is revoked
or expired, because `/needs-link` (the screen that most needs the number) is reached by
exactly those browsers. The name stays public, consistent with the claim page's one-outcome
rule. The setup-code floor lives in `Settings`, so a weak code fails at boot. Normalisation
moves into `config.py` so both modules share one function. OpenAPI routes are switched off
at construction, while `app.openapi()` keeps working for the schema-stability test. The
cross-site guard is a Fetch-Metadata check (`Sec-Fetch-Site`) on unsafe `/api/` methods.
Two alternatives were rejected. An Origin-vs-Host comparison breaks behind proxies that
rewrite `Host`. A CSRF token would add client plumbing that the Fetch-Metadata header makes
unnecessary.

## Implementation Steps
**Model profile:** 1 opus · 4 sonnet · 0 haiku

### Step 1 — Phone only for a recognised browser
**Model:** sonnet — one helper and one call site, both specified.
`backend/src/evertold/auth/deps.py`: change the import to `from sqlalchemy import or_, select`
and add:
```python
def is_recognised_browser(request: Request, db: Session) -> bool:
    """Whether this browser has ever held a session here, live or not.

    Gates what a stranger may learn from public routes. Revoked and expired rows count on
    purpose: `/needs-link` is reached by exactly those browsers, and it is where the help
    number matters most. Two cookies are checked because logout clears only the session
    cookie; the device cookie survives it (BACKLOG item 8).
    """
    settings = get_settings()
    session_raw = request.cookies.get(settings.session_cookie_name)
    device_raw = request.cookies.get(settings.device_cookie_name)
    clauses = [
        *([DeviceSession.token_hash == hash_token(session_raw)] if session_raw else []),
        *([DeviceSession.device_key_hash == hash_token(device_raw)] if device_raw else []),
    ]
    if not clauses:
        return False
    return db.execute(select(DeviceSession.id).where(or_(*clauses)).limit(1)).first() is not None
```
`backend/src/evertold/api/auth.py` `help_contact` (:390): add a `request: Request` parameter.
After reading `steward_name, phone`, set `phone = phone if is_recognised_browser(request, db) else None`.
Import `is_recognised_browser` from `evertold.auth.deps`. Rewrite the docstring: the route is
public, the **name** goes to anyone (the claim page already shows it), and the **phone**
goes only to a recognised browser, with the reason (a stranger scanning instances must not
harvest a family member's number). Update `HelpContactOut`'s docstring
(`api/schemas/auth.py:119-123`) to match. No frontend change, because the footer and
`/needs-link` already render without a phone. Grep `frontend/src` for `help.phone` and
`helpContact` to confirm nothing assumes it is non-null.

### Step 2 — Setup-code floor
**Model:** sonnet — validator plus a function move.
`backend/src/evertold/config.py`:
- Module level, above `Settings`:
  ```python
  SETUP_CODE_MIN_CHARS = 12

  def normalise_setup_code(code: str) -> str:
      """Upper-case and drop spaces and hyphens, so a hand-typed code still matches."""
      return code.upper().replace(" ", "").replace("-", "")
  ```
- New `field_validator("setup_code")` (default after-mode, so it runs after
  `_blank_setup_code_is_unset`), named `_setup_code_is_long_enough`. `None` passes through. If
  the value normalises to `""`, return `None` (the existing "counts as unset" behaviour, now
  in one place). If `len(normalise_setup_code(value)) < SETUP_CODE_MIN_CHARS`, raise
  `ValueError("EVERTOLD_SETUP_CODE needs at least 12 letters or digits (spaces and hyphens do not count). Leave it blank and one is minted for you.")`.
  The message must never contain the value. `hide_input_in_errors` already keeps pydantic
  from echoing it.
`backend/src/evertold/auth/setup_code.py`: delete the body of `normalise` and re-export it:
`from evertold.config import get_settings, normalise_setup_code` and
`normalise = normalise_setup_code`, which keeps the public name used by callers and
`test_setup_code.py`. `_env_code` stays as written. Its emptiness guard is now redundant but
harmless; reword its comment to say the Settings validator is the first line.
Grep `backend/tests` and `frontend/e2e` for `EVERTOLD_SETUP_CODE` and `setup_code=`. Any
fixture code shorter than 12 normalised characters must be lengthened. Known values are
`TEST-SETUP-CODE` (13) and `E2E-SETUP-CODE` (12), both fine.
`.env.example` `EVERTOLD_SETUP_CODE` comment (:79-80): add the line
`# If you set one, use at least 12 letters or digits; shorter codes are refused at boot.`

### Step 3 — No OpenAPI routes
**Model:** sonnet — constructor arguments.
`backend/src/evertold/main.py:321`:
`FastAPI(title="Evertold", version=__version__, lifespan=_lifespan, docs_url=None, redoc_url=None, openapi_url=None)`.
Add a comment above it saying Swagger UI and ReDoc load from a CDN, which the
self-contained invariant forbids, and that the schema map is of no use to a family.
`app.openapi()` still builds the schema for `tests/test_schemas_package.py`. Run that test
to confirm.

### Step 4 — Cross-site state-change guard
**Model:** opus — new security middleware; ordering and fail-open cases matter.
Create `backend/src/evertold/middleware/cross_origin.py`:
- Module docstring explains the gap. `SameSite=Lax` (`auth/sessions.py`) keeps the session
  cookie off requests from *other sites*, but a sibling subdomain on the operator's domain is
  the *same site*. It can submit a `multipart/form-data` POST (attachment upload, import)
  with the cookie attached. Browsers label every request with `Sec-Fetch-Site`, and a
  request this app's own pages send is always `same-origin`. Cite Go 1.25
  `net/http.CrossOriginProtection` as the model.
- Constants: `_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})`,
  `_REFUSED_SITES = frozenset({b"cross-site", b"same-site"})`,
  `_REFUSED = "That request came from another website, so we did not carry it out."`
- `class CrossOriginGuardMiddleware` with `__init__(self, app: ASGIApp) -> None` and
  `async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None`:
  - Pass straight through when `scope["type"] != "http"`, when `scope["method"]` is in
    `_SAFE_METHODS`, or when `not is_api_path(scope["path"])`.
  - Read `sec-fetch-site` from `scope["headers"]` (a list of lower-cased byte pairs; take the
    first match and lower-case the value).
  - If the value is in `_REFUSED_SITES`: `logger.warning("Refused a %s %s from a %s page", method, path, value)`
    (path only, never the query string), then
    `await JSONResponse(status_code=403, content={"detail": _REFUSED})(scope, receive, send)`
    and return **without reading the body**.
  - Otherwise, including a missing header, `none` or `same-origin`, call `self.app`.
    Document why a missing header must pass: the transcriber worker, the Playwright API
    context, curl, and pre-2023 browsers send none, and `SameSite=Lax` still covers those
    browsers against other sites.
- Wire it in `backend/src/evertold/main.py` between the existing two calls:
  `app.add_middleware(BodyLimitMiddleware)`, then `app.add_middleware(CrossOriginGuardMiddleware)`,
  then `app.add_middleware(SecurityHeadersMiddleware)`. The last one added is outermost, so
  security headers land on the 403, and the guard refuses before the body limit reads a byte.
  Update the ordering comment above them (:322-325) to name all three.
- Imports: `import logging`; `from starlette.responses import JSONResponse`;
  `from starlette.types import ASGIApp, Receive, Scope, Send`;
  `from evertold.http_paths import is_api_path`.

### Step 5 — Tests
**Model:** sonnet — written from the Tests table.
Create `backend/tests/test_cross_origin.py` and `backend/tests/test_help_contact.py`. Add the
setup-code rows to `backend/tests/test_setup_code.py` and `backend/tests/test_config.py`.
Add the OpenAPI row to `backend/tests/test_security_headers.py` beside the other "what the
app serves" tests. Follow CLAUDE.md test layering: the guard's boundary cells run against
the middleware alone (a stub ASGI app recording whether it was called, no `client`). Only
one test per branch goes through the app.

## Tests
Shared fixtures: `backend/tests/conftest.py` (`client`, `db_session`, settings cache), `backend/tests/factories.py` (`steward_client`, `login_as`).

| Test (file) | Setup | Expected |
|---|---|---|
| `test_help_contact_hides_phone_from_a_stranger` (test_help_contact.py) | Steward with phone; fresh client, no cookies | 200, real `steward_name`, `phone is None` |
| `test_help_contact_shows_phone_to_a_signed_in_browser` | `steward_client` | phone present |
| `test_help_contact_shows_phone_after_revoke` | sign in, revoke that `DeviceSession`, keep cookies | phone present |
| `test_help_contact_shows_phone_after_logout_via_device_cookie` | sign in, `POST /api/auth/logout` (session cookie cleared, device cookie kept) | phone present |
| `test_help_contact_forged_cookie_is_a_stranger` | random `evertold_session` and `evertold_device` values | `phone is None` |
| `test_is_recognised_browser_no_cookies_is_false` | bare `Request`, `db_session` | `False`, and no query issued |
| `test_setup_code_floor` (test_config.py) | parametrize `ABC`, `ABCD-EFGH-JKL` (11) | `ValidationError` without the value in `str(exc)` |
| `test_setup_code_floor_accepts_twelve` | `ABCD-EFGH-JKLM`, ` abcd efgh jklm ` | accepted |
| `test_setup_code_all_separators_is_unset` | `---`, `" - "` | `settings.setup_code is None` |
| `test_normalise_is_shared` (test_setup_code.py) | — | `setup_code.normalise is config.normalise_setup_code` |
| `test_cross_site_post_refused` (test_cross_origin.py) | stub app; POST `/api/x`, `sec-fetch-site: cross-site` | 403 JSON with `detail`, stub not called, body not received |
| `test_same_site_post_refused` | `same-site` | 403 |
| `test_same_origin_and_none_pass` | parametrize `same-origin`, `none`, header absent | stub called |
| `test_safe_methods_pass_even_cross_site` | parametrize GET/HEAD/OPTIONS, `cross-site` | stub called |
| `test_non_api_path_passes` | POST `/join`, `cross-site` | stub called |
| `test_header_value_case_insensitive` | `Cross-Site` | 403 |
| `test_cross_site_logout_refused_through_app` | `steward_client`, POST `/api/auth/logout` with `Sec-Fetch-Site: cross-site` | 403, security headers present, session still valid on a follow-up `GET /api/auth/me` |
| `test_openapi_routes_are_not_served` (test_security_headers.py) | `client` GET `/docs`, `/redoc`, `/openapi.json` | none returns Swagger/ReDoc HTML or a JSON schema (404, or the SPA shell when static is mounted) |

## Verification
- `just check-fast`
- `just check-e2e-smoke edge-states.spec.ts onboarding-drill.spec.ts` (revoked-device help
  footer; setup-code bootstrap; every browser POST now passes the guard)
- Smoke with `just dev-api` running:
  - `curl -s localhost:8000/api/auth/help-contact` returns `"phone":null`.
  - `curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Sec-Fetch-Site: cross-site' localhost:8000/api/auth/logout` prints `403`.
  - The same request with `same-origin` prints `204`.
  - `curl -s localhost:8000/openapi.json` does not return a schema.
