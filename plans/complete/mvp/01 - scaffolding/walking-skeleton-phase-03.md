# Plan: Walking Skeleton — Phase 3: Production serving + e2e

## Phase Context

Phase 3 of 4. Phases 1–2 delivered the backend (`/api/health`, WAL, Alembic) and the SPA
(static build, tokens, health page via dev proxy). This phase makes FastAPI serve the built
SPA with an SPA fallback (the production shape), adds the two-project Playwright suite
running against that shape, and completes the `just check` pre-commit gate.
Run after `walking-skeleton-phase-02.md` is complete and all its tests pass. Strategy:
`plans/scaffolding/strategy-walking-skeleton.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

The whole point of the walking skeleton is proving one container can serve everything. This
phase closes that loop locally: uvicorn serves the built SPA + API, and Playwright verifies
the rendered health data on desktop Chromium and an iPhone-class viewport against exactly
that server — not the Vite dev server.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| App factory to extend | `backend/src/evertold/main.py` — `create_app()` |
| Settings (`static_dir`) | `backend/src/evertold/config.py` — already has `static_dir: Path \| None` |
| Test fixtures | `backend/tests/conftest.py` — `client` fixture (parametrize with static dir) |
| SPA build output | `frontend/build/` (`index.html` fallback + `_app/` assets) |
| Test-id hooks | `frontend/src/routes/+page.svelte` — `data-testid="health-headline"` / `health-detail` |

## Approach

Static serving is a catch-all GET route registered after the API router: resolve the
requested path inside `static_dir`; serve the file if it exists, otherwise serve
`index.html` (SPA fallback). A `resolve()` + `is_relative_to()` guard blocks path
traversal. `StaticFiles(html=True)` was rejected — it 404s deep links instead of falling
back. Playwright's `webServer` boots `uv run uvicorn` with `EVERTOLD_STATIC_DIR` pointed at
`frontend/build` and a throwaway data dir, so e2e exercises the identical code path the
container will use. Two projects: Desktop Chrome and `devices['iPhone 13']`.

## Implementation Steps

### Step 1 — SPA serving in the app factory
**Model:** opus — security boundary (path traversal) + route-precedence subtleties.
Edit `backend/src/evertold/main.py` to:

```python
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from evertold import __version__
from evertold.api import api_router
from evertold.config import get_settings


def _spa_response(static_dir: Path, requested: str) -> FileResponse:
    index = static_dir / "index.html"
    candidate = (static_dir / requested).resolve()
    if candidate.is_relative_to(static_dir.resolve()) and candidate.is_file():
        return FileResponse(candidate)
    return FileResponse(index)


def create_app() -> FastAPI:
    app = FastAPI(title="Evertold", version=__version__)
    app.include_router(api_router)

    settings = get_settings()
    if settings.static_dir is not None:
        static_dir = settings.static_dir

        @app.get("/{requested:path}", include_in_schema=False)
        def spa(requested: str) -> FileResponse:
            if requested.startswith("api/") or requested == "api":
                raise HTTPException(status_code=404)
            return _spa_response(static_dir, requested)

    return app


app = create_app()
```

Notes: the API router is registered first, so real `/api/*` routes win; the explicit
`api/` guard keeps unknown API paths returning JSON 404s instead of the SPA shell (asserted
by phase-1's `test_unknown_api_path_is_404`, which must stay green in both modes).

### Step 2 — Backend tests for SPA serving
**Model:** sonnet — tests fully specified below; fixture variant is the only wrinkle.
Add to `backend/tests/conftest.py` a `spa_client` fixture: same as `client` but first
builds a fake SPA dir under `tmp_path/"static"` containing `index.html`
(`<html><body>spa-shell</body></html>`) and `_app/immutable/app.js` (`console.log(1)`),
and sets `EVERTOLD_STATIC_DIR` to it. Create `backend/tests/test_spa_serving.py` per the
Tests table.

### Step 3 — Playwright install + config
**Model:** opus — webServer/env wiring across the two packages is the judgment-heavy part.
From `frontend/`: `npm install -D @playwright/test` and `npx playwright install chromium webkit`.
Create `frontend/playwright.config.ts`:

```ts
import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
    testDir: 'e2e',
    fullyParallel: true,
    reporter: 'list',
    use: {
        baseURL: 'http://127.0.0.1:8173'
    },
    projects: [
        { name: 'desktop-chromium', use: { ...devices['Desktop Chrome'] } },
        { name: 'mobile-iphone', use: { ...devices['iPhone 13'] } }
    ],
    webServer: {
        command:
            'uv run --project ../backend uvicorn evertold.main:app --port 8173',
        port: 8173,
        reuseExistingServer: false,
        env: {
            EVERTOLD_STATIC_DIR: '../frontend/build',
            EVERTOLD_DATA_DIR: './test-results/e2e-data'
        }
    }
});
```

Note: `uv run --project ../backend` runs from `frontend/` as cwd, so the env paths above
are relative to `frontend/` — verify at implementation time that uvicorn resolves them
(if not, switch both to absolute via a small `path.resolve()` in the config). The build
must exist first; the `test-e2e` recipe (Step 5) enforces `build-web` ordering.

### Step 4 — E2E spec
**Model:** sonnet — two tests, fully specified against existing test-ids.
Create `frontend/e2e/health.spec.ts`:

```ts
import { expect, test } from '@playwright/test';

test('renders live health data from the API', async ({ page }) => {
    await page.goto('/');
    await expect(page.getByTestId('health-headline')).toContainText('Evertold v0.1.0');
    await expect(page.getByTestId('health-detail')).toContainText(
        'Your memories are stored safely.'
    );
});

test('deep links fall back to the SPA shell', async ({ page }) => {
    await page.goto('/some/deep/link');
    await expect(page.getByTestId('health-headline')).toBeVisible();
});
```

Both run in both projects (desktop + iPhone) automatically — 4 executions total.

### Step 5 — Task recipes + full gate
**Model:** sonnet — recipe wiring with an immediate runnable check.
Append/update in root `justfile`:

```just
# Build the SPA and serve it from FastAPI (production shape, no Vite)
serve-prod: build-web
    cd backend && EVERTOLD_STATIC_DIR=../frontend/build uv run uvicorn evertold.main:app --port 8000

# Playwright e2e against the built app (both projects)
test-e2e: build-web
    cd frontend && npx playwright test

# Everything: the pre-commit gate
check: lint-api test-api lint-web test-web test-e2e
```

Also add an alias `build: build-web` (the backend has no build step; the Docker image is
phase 4). Run `just check` and fix anything red.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_root_serves_index` (pytest) | `spa_client`; `GET /` | 200, body contains `spa-shell` |
| `test_asset_served_directly` | `GET /_app/immutable/app.js` | 200, body is the JS file, not the shell |
| `test_deep_link_falls_back_to_index` | `GET /journal/some-entry` | 200, body contains `spa-shell` |
| `test_api_404_not_swallowed_by_spa` | `spa_client`; `GET /api/nope` | 404 JSON, body does **not** contain `spa-shell` |
| `test_traversal_blocked` | `GET /..%2f..%2fpyproject.toml` and `GET /../pyproject.toml` | response is the SPA shell (200) or 404 — never file contents outside `static_dir` |
| `test_health_still_ok_without_static_dir` | plain `client` fixture | phase-1 suite green (no static dir → API-only app) |
| `renders live health data from the API` (e2e) | webServer + built SPA | headline shows `Evertold v0.1.0`, detail shows safe-storage copy — in both projects |
| `deep links fall back to the SPA shell` (e2e) | `goto('/some/deep/link')` | health headline visible — in both projects |

Fixtures: `backend/tests/conftest.py` (`client`, new `spa_client`).

## Verification

```
cd backend && uv run pytest -x -q                    # phase-1 + SPA tests all pass
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
just test-e2e                                        # 4 e2e executions green
just check                                           # entire gate green, 0 warnings
just serve-prod                                      # manual: http://localhost:8000 renders
                                                     # health page with no Vite involved
```

Hand off to qa-boundary-tester per workflow before commit (traversal guard is a priority
review target).
