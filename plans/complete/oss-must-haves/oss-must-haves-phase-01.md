## Phase Context
Phase 1 of 2. Strategy: `plans/oss-must-haves/strategy-oss-must-haves.md`. Nothing from this
feature exists yet; public-release phases 1–2 (privacy scrub, security pass) are done. This phase
adds the licence, the single-source version, the `EVERTOLD_SOURCE_URL` setting + public
`GET /api/about`, and the **About Evertold** screen (AGPL §13 source offer) reachable from every
role's shell and signed-out. Phase 2 adds the repository policy documents.
Run first. Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan <this
file>` — it resumes from its checkpoint.

# Plan: Licence, version and the in-app source offer

## Context
Evertold goes public under AGPL-3.0-or-later. AGPL §13 obliges anyone running a (modified) copy as
a network service to offer its users the source, so the app itself must show a source link, and
an operator of a fork must be able to repoint it. Bug reports also need a version a user can read
off a screen. Today there is no `LICENSE`, no licence fields, two disagreeing versions (backend
`0.1.0`, frontend `0.0.1`) and no About screen.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Version constant | `backend/src/evertold/__init__.py` (`__version__`), imported by `api/health.py`, `main.py:329,383` |
| Public router + inline model precedent | `backend/src/evertold/api/health.py` |
| Router aggregation | `backend/src/evertold/api/__init__.py` (`api_router.include_router(...)`, line 23ff) |
| Settings + URL validator | `backend/src/evertold/config.py` — `Settings` (`env_prefix="EVERTOLD_"`), `public_base_url` (line 117), `_public_base_url_is_absolute_http` (352-362), `get_settings()` (lru-cached) |
| Settings override in tests | `backend/tests/test_health.py:37-55` (`monkeypatch.setenv` → `get_settings.cache_clear()` → `TestClient(create_app())`, clear again in `finally`) |
| Repo-file test style | `backend/tests/test_env_example.py` (`REPO_ROOT = Path(__file__).resolve().parents[2]`) |
| Frontend loader precedent | `frontend/src/lib/health.ts`, `frontend/src/lib/health.test.ts` |
| Standalone public page | `frontend/src/routes/needs-link/+page.svelte` |
| Signed-out allow-list | `frontend/src/lib/session.ts:17` `PUBLIC_PATHS` |
| Settings sheet link rows | `frontend/src/lib/components/SettingsSheet.svelte` ("About you", Trash sections) + `settingsSheet.svelte.test.ts` |
| Steward nav | `frontend/src/routes/admin/+layout.svelte` `<nav>` (links with `data-testid="nav-*"`) |
| Login secondary link | `frontend/src/routes/login/+page.svelte:114` (`login-forgot-link`) |
| Screen registry (drives a11y/titles/ux sweeps) | `frontend/e2e/screens.ts` `SCREENS`, invariants in `screens.test.ts` |
| Role sign-in helpers | `frontend/e2e/steward.ts::signInAsSteward(page)`, `frontend/e2e/viewer.ts::aFamily(browser, page, prefix)` (→ `.viewer.page`, `.journaler`, `.dispose()`), `frontend/e2e/journaler.ts::signInAsNewJournaler(browser, page, prefix)` |
| Copy | `frontend/src/lib/strings.ts` (`titles` block line 9, top-level blocks) |
| Threat-model public surface | `docs/ops/SECURITY.md` § "What a stranger can learn without signing in" (line 225) |

## Approach
A new public, DB-free `GET /api/about` returns `{name, version, licence, source_url}`; `source_url`
comes from a validated `EVERTOLD_SOURCE_URL` (default the upstream repo) so a fork operator can meet
their AGPL obligation by setting one env var, and a blank/relative value refuses boot rather than
silently dropping the offer. The frontend gets a top-level `/about-evertold` page (`/about` is
taken by the Journaler's "About you"), allowed signed-out via `PUBLIC_PATHS`, linked from the shared
Settings sheet (Journaler + Viewer), the admin header nav (Steward) and the login screen — no new
bottom tab. If `/api/about` cannot be reached (offline elder device), the page still renders the
licence line and the upstream source link, with "version not known right now". Rejected: extending
`/api/health` (it is the ops probe and hits SQLite) and `/api/features` (requires a session).

## Implementation Steps
**Model profile:** 1 opus · 6 sonnet · 0 haiku

### Step 1 — LICENSE, manifest licence fields, single-source version
**Model:** sonnet — mechanical edits with a build check as backstop.
- `LICENSE`: fetch, do not retype:
  `curl -fsSL https://www.gnu.org/licenses/agpl-3.0.txt -o LICENSE` (repo root). Check: first
  non-blank line is `GNU AFFERO GENERAL PUBLIC LICENSE`, contains `Version 3, 19 November 2007`,
  ~34 KB, LF line endings kept as fetched. No edits to the text.
- `backend/src/evertold/__init__.py`: `__version__ = "1.0.0"` with a comment above it: the single
  source of the app version — `pyproject.toml` reads it via `[tool.hatch.version]`, `/api/health`
  and `/api/about` report it, `CHANGELOG.md` records it; bump here only.
- `backend/pyproject.toml` `[project]`: delete `version = "0.1.0"`; add `dynamic = ["version"]` and
  `license = "AGPL-3.0-or-later"` (PEP 639 SPDX string; no `license-files` — PEP 639 forbids `..`
  paths and `LICENSE` sits at repo root). `[build-system] requires = ["hatchling>=1.27"]` (first
  hatchling with PEP 639 expressions). Add:
  ```toml
  [tool.hatch.version]
  path = "src/evertold/__init__.py"
  ```
  Then `cd backend && uv lock` (CI runs `uv sync --locked`; commit the uv.lock change).
- `worker/transcriber/pyproject.toml`: add `license = "AGPL-3.0-or-later"` under `description`;
  `requires = ["hatchling>=1.27"]`; version stays `0.1.0` (independently versioned worker).
  `cd worker/transcriber && uv lock`.
- `frontend/package.json`: `"version": "1.0.0"`, add `"license": "AGPL-3.0-or-later"` after it;
  keep `"private": true`. Sync the lockfile root entry: `cd frontend && npm install
  --package-lock-only --ignore-scripts`.
- Sanity: `cd backend && uv build --wheel --out-dir "$TEMP/evertold-wheel"` and the same for the
  worker — both must succeed (proves hatchling accepts the licence expression + dynamic version).

### Step 2 — `EVERTOLD_SOURCE_URL` setting, `GET /api/about`, backend tests
**Model:** opus — settings validator generalisation + lru-cached settings in test wiring (known silent-failure area).

Files (paths relative to the repo root):

**`backend/src/evertold/config.py`**
- In `class Settings(BaseSettings)` directly below `public_base_url: str = "http://localhost:8000"`
  (line 117) add:
  ```python
  # Where this instance's source code lives — the About screen's "Source code" link, which is
  # how a network user is offered the source under AGPL-3.0 §13. Running a modified copy? Point
  # this at *your* modified source. Must be an absolute http(s) URL; blank is refused at boot so
  # the offer can never silently disappear.
  source_url: str = "https://github.com/TheGeneCode/EverTold"
  ```
- Generalise the existing validator at lines 352-362 to cover both fields — no second copy:
  ```python
  @field_validator("public_base_url", "source_url")
  @classmethod
  def _url_is_absolute_http(cls, value: str, info: ValidationInfo) -> str:
      """Claim links are built from `public_base_url`; the About screen links `source_url`."""
      parts = urlsplit(value)
      if parts.scheme not in ("http", "https") or not parts.netloc:
          raise ValueError(
              f"EVERTOLD_{(info.field_name or '').upper()} must be an absolute http(s) URL, "
              "e.g. https://evertold.example.org."
          )
      return value
  ```
  `ValidationInfo` and `urlsplit` are already imported (line 9 / existing use). The
  `public_base_url` message text is unchanged for that field — grep `backend/tests` for
  `"absolute http"` and keep any assertion passing.

**`backend/src/evertold/api/about.py`** (new):
```python
"""What this instance is and where its source lives — public, no database, no session.

The About screen reads this to make the AGPL-3.0 §13 source offer, so it must answer for a
signed-out visitor too. Listed in docs/ops/SECURITY.md § What a stranger can learn.
"""

import logging

from fastapi import APIRouter
from pydantic import BaseModel

from evertold import __version__
from evertold.config import get_settings

logger = logging.getLogger(__name__)

router = APIRouter()

#: SPDX identifier; mirrors `license` in backend/pyproject.toml and the root LICENSE.
LICENCE = "AGPL-3.0-or-later"


class AboutReport(BaseModel):
    name: str
    version: str
    licence: str
    source_url: str


@router.get("/about")
def read_about() -> AboutReport:
    return AboutReport(
        name="Evertold", version=__version__, licence=LICENCE, source_url=get_settings().source_url
    )
```
(Read `get_settings()` inside the handler, never at import — `api/__init__.py:44` explains why.)
No log line per request (it is polled by every About visit; nothing worth recording).

**`backend/src/evertold/api/__init__.py`**: `from evertold.api.about import router as about_router`
(alphabetical, before `admin`), and `api_router.include_router(about_router)` directly after
`health_router`. The router is mounted under `/api` by the existing aggregation — confirm the
final path is `/api/about` in the test. `Cache-Control: no-store` and the cross-site guard apply
automatically (GET is safe).

**`backend/tests/test_about.py`** (new) — layering per CLAUDE.md: validation cells on `Settings`
directly (no client); one endpoint test per branch:
- `test_about_reports_version_licence_and_default_source(client)` — `client.get("/api/about")`
  → 200, `version == __version__`, `licence == "AGPL-3.0-or-later"`,
  `source_url == "https://github.com/TheGeneCode/EverTold"`, `name == "Evertold"`.
- `test_about_follows_configured_source_url(tmp_path, monkeypatch)` — copy the
  `test_health.py:37-55` pattern exactly: `monkeypatch.setenv("EVERTOLD_DATA_DIR", ...)`,
  `monkeypatch.setenv("EVERTOLD_SOURCE_URL", "https://example.org/our-fork")`,
  `get_settings.cache_clear()`, `db.reset_engine()`, `with TestClient(create_app()) as c:` …,
  and in `finally` `db.reset_engine(); get_settings.cache_clear()` — a missed `cache_clear` leaks
  the override into every later test in the worker. Assert the override is returned.
- `test_about_needs_no_session(client)` — the `client` fixture is signed-out by default; if not,
  build a fresh `TestClient` without cookies; assert 200 (guards against someone adding an auth
  dependency, which would break the AGPL offer for signed-out visitors).
- `@pytest.mark.parametrize("value", ["", "github.com/x", "ftp://example.org/x", "/relative"])`
  `test_source_url_must_be_absolute_http(value)` — `pytest.raises(ValidationError, match="EVERTOLD_SOURCE_URL")`
  around `Settings(source_url=value)`; plus one passing cell `Settings(source_url="http://lan.example/src")`.

**`backend/tests/test_release_metadata.py`** (new, pure file reads, no fixtures):
- `test_frontend_version_matches_backend` — `json.loads((REPO_ROOT/"frontend/package.json").read_text())["version"] == evertold.__version__`.
- `test_backend_version_is_read_from_package` — `tomllib` on `backend/pyproject.toml`:
  `"version" in project["dynamic"]`, `"version" not in project`, and
  `tool.hatch.version.path == "src/evertold/__init__.py"`.
- `test_every_manifest_declares_agpl` — backend + worker pyproject `project.license` and
  frontend `package.json["license"]` all equal `"AGPL-3.0-or-later"`; `package.json["private"] is True`.
- `test_licence_file_is_verbatim_agpl3` — `LICENSE` exists, its first non-blank line stripped is
  `GNU AFFERO GENERAL PUBLIC LICENSE` and it contains `Version 3, 19 November 2007`.

### Step 3 — Document the setting and the new public route
**Model:** sonnet — small doc edits with an existing hygiene test.
- `.env.example`: below `EVERTOLD_PUBLIC_BASE_URL=...` (line 40) add a blank line, then comment
  lines **above** the key (never inline — `test_env_example_has_no_inline_comments`):
  ```
  # Where this instance's source code can be downloaded. Evertold is AGPL-3.0: if you run a
  # modified copy for other people, set this to the URL of YOUR modified source — the About
  # screen links it for every user. Must be an absolute http(s) URL.
  EVERTOLD_SOURCE_URL=https://github.com/TheGeneCode/EverTold
  ```
- `README.md` env-var reference table (the one with `EVERTOLD_LOG_LEVEL` at ~line 280; match its
  column order `| key | optional | default | description |`): add a `EVERTOLD_SOURCE_URL` row —
  optional, default `https://github.com/TheGeneCode/EverTold`, "Source link on the About screen
  (AGPL-3.0 §13). Set it to your fork's source if you run modified code. Blank or non-http(s) is
  refused at boot." If a second env table exists (~line 1205), add the row there only if that
  table lists all keys.
- `docs/ops/SECURITY.md` § "What a stranger can learn without signing in": add bullet
  `` - `/api/about`: name, version, licence and the configured source URL — the AGPL source offer, public on purpose. ``
  and change the `/api/health` bullet's "The version is public via the About screen anyway" so it
  stays true (it now is).

### Step 4 — Frontend loader and copy
**Model:** sonnet — modeled on `health.ts`.
- `frontend/src/lib/about.ts` (new):
  ```ts
  import { strings } from '#lib/strings.ts';

  /** Mirrors `AboutReport` in backend/src/evertold/api/about.py. */
  export interface AboutReport { name: string; version: string; licence: string; source_url: string; }

  /** What the About screen renders. */
  export interface AboutView { versionLine: string; sourceUrl: string; }

  /** Upstream source — shown only when `/api/about` is unreachable (an offline elder device).
   * The backend default in config.py is the source of truth; this is the offline fallback. */
  export const UPSTREAM_SOURCE_URL = 'https://github.com/TheGeneCode/EverTold';

  /** Pure: a report (or null when the fetch failed) to display copy. Never throws. */
  export function describeAbout(report: AboutReport | null): AboutView

  /** Fetches `/api/about`; `fetchFn` is injectable so tests need no network. Throws on !ok. */
  export async function fetchAbout(fetchFn: typeof fetch = fetch): Promise<AboutReport>
  ```
  `describeAbout(null)` → `{ versionLine: strings.about.versionUnknown, sourceUrl: UPSTREAM_SOURCE_URL }`;
  a report with blank `source_url` (defensive — backend refuses it) also falls back to upstream.
- `frontend/src/lib/strings.ts`:
  - `titles`: `aboutEvertold: 'About Evertold — Evertold'`.
  - New top-level block `about` (place after `settings`):
    ```ts
    about: {
      heading: 'About Evertold',
      intro: 'Evertold is free software. You can see and copy the code that runs it.',
      version: (version: string) => `Version ${version}`,
      versionUnknown: 'We could not check the version just now.',
      licence: 'It is shared under the GNU Affero General Public License, version 3 or later.',
      sourceLink: 'See the source code',
      back: 'Back',
      openLink: 'About Evertold',
      settingsExplain: 'Version, licence and where the code lives.'
    },
    ```
- `frontend/src/lib/session.ts` `PUBLIC_PATHS`: add `'/about-evertold'` with a one-line comment
  (AGPL §13: a signed-out visitor is a network user too).

### Step 5 — The About screen and its registry entry
**Model:** sonnet — standalone page modeled on `needs-link`.
- `frontend/src/routes/about-evertold/+page.svelte` (new). Script: `$state<AboutView>(describeAbout(null))`
  initial value (renders instantly, offline-safe), then in `onMount` `fetchAbout().then((r) => (view = describeAbout(r))).catch(() => {})`.
  Markup (classes as in `needs-link/+page.svelte`, ≥18px via base, `min-h-touch` targets):
  `<svelte:head><title>{strings.titles.aboutEvertold}</title></svelte:head>`;
  `<main ... data-testid="about-evertold">` → `<h1>{strings.about.heading}</h1>`,
  `<p>{strings.about.intro}</p>`, `<p data-testid="about-version">{view.versionLine}</p>`,
  `<p>{strings.about.licence}</p>`,
  `<a class="flex min-h-touch items-center underline" href={view.sourceUrl} rel="noopener noreferrer" data-testid="about-source-link">{strings.about.sourceLink}</a>`
  (no `target="_blank"` — an installed PWA opens external links in the browser anyway, and a new
  tab strands elders), and a `Back` button (`data-testid="about-back"`, `min-h-touch`, bordered
  like the Settings close button) calling `history.length > 1 ? history.back() : goto(resolve('/'))`
  (`/` routes a signed-in person to their landing surface). The external `href` is not a
  SvelteKit route, so it is not wrapped in `resolve` — add the repo's eslint-disable for
  `svelte/no-navigation-without-resolve` on that line only if the linter demands it, with a reason.
- `frontend/e2e/screens.ts` `SCREENS`: add after `needs-link`'s entry
  `{ id: 'about-evertold', path: '/about-evertold', persona: 'public', ready: 'about-source-link', elderFacing: true }`
  — this enrols the page in the existing a11y, titles and ux-rules sweeps.

### Step 6 — Navigation entry points
**Model:** sonnet — three small link additions following existing markup.
- `frontend/src/lib/components/SettingsSheet.svelte`: new `<section class="mt-6">` placed after the
  Refresh section and **outside** every `hasOwnJournal`/`isSteward` gate (a pure Viewer must reach
  it): `<h3 class="text-lg font-semibold">{strings.about.heading}</h3>`,
  `<p class="mt-1 text-neutral-600">{strings.about.settingsExplain}</p>`,
  `<a class="mt-2 inline-flex min-h-touch items-center underline" href={resolve('/about-evertold')} data-testid="settings-about-evertold-link">{strings.about.openLink}</a>`.
- `frontend/src/routes/admin/+layout.svelte` `<nav>`: append after Backups
  `<a class="flex min-h-touch items-center underline" href={resolve('/about-evertold')} data-testid="nav-about-evertold">{strings.about.openLink}</a>`.
- `frontend/src/routes/login/+page.svelte`: below the `login-forgot-link` anchor, the same anchor
  shape with `data-testid="login-about-evertold-link"`. Secondary text link; the screen's one
  primary action stays Sign in.

### Step 7 — Frontend unit tests and the role e2e
**Model:** sonnet — tests from the table below, on existing fixtures.
- `frontend/src/lib/about.test.ts` (new; style of `health.test.ts`).
- `frontend/src/lib/components/settingsSheet.svelte.test.ts`: extend with the Viewer-without-journal
  case (reuse the file's existing `readAuth`/`db` setup for a person with `journal_id: null`).
- `frontend/e2e/shell-guard.spec.ts`: add the four role tests from the table (this spec already
  signs in all three roles; name it in Verification).

## Tests
Shared fixtures: backend `backend/tests/conftest.py` (`client`, `run_migrations`); e2e
`frontend/e2e/fixtures.ts` + helpers named above.

| Test | Setup | Expected |
|---|---|---|
| `test_about.py::test_about_reports_version_licence_and_default_source` | `client` | 200; `version == __version__`, licence `AGPL-3.0-or-later`, upstream URL |
| `test_about.py::test_about_follows_configured_source_url` | env `EVERTOLD_SOURCE_URL=https://example.org/our-fork`, cache cleared, fresh app | payload `source_url` is the override |
| `test_about.py::test_about_needs_no_session` | cookie-less client | 200 |
| `test_about.py::test_source_url_must_be_absolute_http[...]` | `Settings(source_url=v)` for `""`, `github.com/x`, `ftp://…`, `/relative` | `ValidationError` naming `EVERTOLD_SOURCE_URL`; `http://lan.example/src` accepted |
| `test_release_metadata.py` (4 tests) | file reads | versions agree; dynamic version path; AGPL in all three manifests, `private: true`; LICENSE header |
| `test_env_example.py` (existing) | — | still green with the new key |
| `about.test.ts` › describeAbout maps a report | report with version `1.0.0`, custom URL | `versionLine === 'Version 1.0.0'`, `sourceUrl` = custom |
| `about.test.ts` › describeAbout(null) falls back | `null` | `versionUnknown` copy, `UPSTREAM_SOURCE_URL` |
| `about.test.ts` › blank source_url falls back | report with `source_url: ''` | `UPSTREAM_SOURCE_URL` |
| `about.test.ts` › fetchAbout | mocked fetch ok / 500 | called with `/api/about`; resolves JSON / rejects |
| `settingsSheet.svelte.test.ts` › About link for a pure Viewer | auth `journal_id: null`, `is_steward: false` | `settings-about-evertold-link` present, href `/about-evertold` |
| `session.test.ts` (extend) › decideBootRoute keeps signed-out `/about-evertold` | status set up, signed out | `{ kind: 'stay' }` |
| `shell-guard.spec.ts` › Steward reaches About from the admin header | `signInAsSteward` | click `nav-about-evertold` → URL `/about-evertold`, `about-version` contains `Version`, `about-source-link` href starts `https://` |
| `shell-guard.spec.ts` › Journaler reaches About from Settings | `signInAsNewJournaler` | `settings-open` → `settings-about-evertold-link` → same assertions |
| `shell-guard.spec.ts` › Viewer reaches About from Settings | `aFamily(...).viewer.page` | same |
| `shell-guard.spec.ts` › signed-out visitor reaches About from login | fresh context, `/login` | `login-about-evertold-link` → page renders, not redirected to `/needs-link` |

## Verification
- `just check-fast` (lint at 0 warnings + unit tests, both stacks + worker).
- `just check-e2e-smoke shell-guard titles` — the extended role spec plus the titles sweep that
  now includes `/about-evertold`.
- `just test-matrix-fast` — touches the admin header nav and the Settings sheet shown in both shells.
- `cd backend && uv lock --check` and `cd worker/transcriber && uv lock --check` (CI's `--locked` will fail otherwise).
- Smoke (intent): run `just dev-api` and `just dev-web`; sign in as the dev Steward → admin header
  "About Evertold" shows `Version 1.0.0` and links `https://github.com/TheGeneCode/EverTold`;
  restart the API with `EVERTOLD_SOURCE_URL=https://example.org/fork` → link follows; with
  `EVERTOLD_SOURCE_URL=` (blank) → boot refused with a message naming `EVERTOLD_SOURCE_URL`;
  `curl -s localhost:8000/api/about` without a cookie returns the JSON.
