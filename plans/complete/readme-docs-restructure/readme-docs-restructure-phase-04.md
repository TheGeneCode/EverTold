## Phase Context
Phase 4 of 5. Phases 1–3 added the link checker (`just lint-docs`, which also flags images
without alt text), `docs/CONFIGURATION.md`, `docs/API.md`, `docs/DEVELOPMENT.md`,
`docs/USER-GUIDE.md`. The User Guide has four `<!-- screenshot: NAME -->` markers. This phase
adds a re-runnable `just screenshots` that renders the fictional demo family, commits four PNGs
under `docs/images/`, wires them into the User Guide, and guards their size. Index:
`plans/readme-docs-restructure/strategy-readme-docs-restructure.md`.
Run after `readme-docs-restructure-phase-03.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes from
its checkpoint.

# Plan: Re-runnable documentation screenshots

## Context
The repo has no screenshots (finding F12). A stranger deciding whether to run this for their
parents should see the elder's screen before reading anything else. Hand-made screenshots go
stale with the first UI change, so they come from a script over the demo seed and can be
regenerated with one command.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| One-instance Playwright config pattern | `frontend/playwright.drill.config.ts` (whole file: own port, own data dir, `workers: 1`, `fullyParallel: false`, single `webServer` object, `instanceOrigins` in `use`) |
| Instance helpers | `frontend/e2e/instances.ts`: `makeInstance(index, port, dataDirName)` → `{ origin, port, dataDir }`, `backendCommand(port)` (alembic upgrade + uvicorn), `backendEnv(instance)` (STATIC_DIR, DATA_DIR, PUBLIC_BASE_URL, COOKIE_SECURE=0, …) |
| `baseURL` fixture | `frontend/e2e/fixtures.ts` (resolves `instanceOrigins[parallelIndex]`); import `test`/`expect` from `./fixtures` as other specs do |
| Demo cast | `python -m evertold.demo_seed --force --base-url ORIGIN --json PATH` (`backend/src/evertold/demo_seed/__main__.py:29-56`); the manifest (`report.py:48-74`) has `steward.display_name`, `steward.password`, `steward.login_url`, `personas[]` with `key`, `display_name`, `role` (`journaler`/`viewer`), `claim_url`. Journalers: `marjorie`, `harold`; Viewers: `ruth`, `dana`, `sam`, … (`personas.py:40-72`). All fictional (`@demo.test`) |
| Main suite's testMatch (must not pick up the new file) | `frontend/playwright.config.ts:71` `playwrightOnly = /^(?!.*onboarding-drill\.spec\.ts$).*\.spec\.ts$/`; Vitest `include` in `frontend/vite.config.ts:70` is `src/**/*.{test,spec}.{js,ts}` and `e2e/*.test.ts` — a `.shot.ts` suffix is claimed by neither |
| Recipe pattern | `justfile` `drill-onboarding:` (depends on `build-web`, wipes its data dir under Git Bash first) |
| Screens to capture | Journaler `/home` (Today's question), the editor reached from it; Viewer `/feed` → `/read/[id]`; Steward `/admin` (people list) |

## Approach
A dedicated config, modelled on the drill config, starts one backend whose webServer command
first runs the demo seed into its own data dir, then serves the built SPA. One spec signs in as
each persona through the real flows (claim link for Journaler and Viewer, password for the
Steward) and writes viewport-only PNGs straight into `docs/images/`. Size is controlled at
capture time (iPhone at DPR 2), and a pytest guard keeps it controlled. Rejected: driving
`just demo` (Windows-only PowerShell, opens a real browser) and adding the shots to the main e2e
suite (they would run on every project and every night, for no test value).

## Implementation Steps
**Model profile:** 0 opus · 5 sonnet · 0 haiku

### Step 1 — `frontend/playwright.screenshots.config.ts`
**Model:** sonnet — close copy of the drill config.

New file `frontend/playwright.screenshots.config.ts`:

```ts
import path from 'node:path';
import { defineConfig, devices } from '@playwright/test';
import { backendCommand, backendEnv, makeInstance } from './e2e/instances';

// Its own port (drill is 8174, the main suite 8180+) and its own data dir, wiped by
// `just screenshots` before every run so the seed always starts clean.
const shots = makeInstance(0, 8176, 'shots-data');
export const origin = shots.origin;
export const manifestPath = path.join(shots.dataDir, 'personas.json');

export default defineConfig<{ fontScale: number }, { instanceOrigins: string[] }>({
	testDir: 'e2e',
	testMatch: /docs-screenshots\.shot\.ts/,
	fullyParallel: false,
	workers: 1,
	reporter: 'list',
	use: { instanceOrigins: [shots.origin], colorScheme: 'light', locale: 'en-US', timezoneId: 'UTC' },
	projects: [{ name: 'docs-screenshots', use: { ...devices['Desktop Chrome'] } }],
	webServer: {
		// Seed first (fictional demo cast; --force because the dir has no .demo-seed marker yet),
		// then the same alembic + uvicorn command every e2e backend uses.
		command:
			`uv run --project ../backend python -m evertold.demo_seed --force ` +
			`--base-url ${shots.origin} --json "${manifestPath}" && ${backendCommand(shots.port)}`,
		port: shots.port,
		reuseExistingServer: false,
		env: backendEnv(shots)
	}
});
```
Phones are emulated per test with `browser.newContext({ ...devices['iPhone 13'],
deviceScaleFactor: 2 })`, so one project is enough. Check that `makeInstance` creates the data
dir, or that the seed creates `EVERTOLD_DATA_DIR`. If neither does, have the recipe
`mkdir -p` it. Confirm `--json` accepts an absolute Windows path.

### Step 2 — `frontend/e2e/docs-screenshots.shot.ts`
**Model:** sonnet — Playwright against known routes; read each route's `+page.svelte` for stable locators.

New file `frontend/e2e/docs-screenshots.shot.ts`:
- Read the manifest with `fs.readFileSync(manifestPath, 'utf8')` inside the test (the webServer
  has run by then). Type it: `{ steward: { display_name: string; password: string; login_url:
  string }; personas: { key: string; display_name: string; role: string; claim_url: string }[] }`.
- `const OUT = path.resolve(__dirname, '../../docs/images')`, created with `fs.mkdirSync(OUT, {
  recursive: true })`.
- Helper `shoot(page, name)`: wait for `document.fonts.ready` and for the screen's main heading
  to be visible, then call `page.screenshot({ path: path.join(OUT, `${name}.png`), animations:
  'disabled', caret: 'hide' })` (viewport only, never `fullPage`).
- Each shot uses a fresh `browser.newContext(...)`, closed afterwards:
  1. `journaler-today` — iPhone 13, DPR 2. `page.goto(marjorie.claim_url)`, finish the claim
     flow the way `frontend/e2e/journaler.ts` / `onboarding-drill.spec.ts` do, land on `/home`,
     wait for Today's question. Shoot.
  2. `journaler-write` — same context. Tap the primary action that answers the question, type
     two plain sentences of fictional memory ("We walked to the lake every Sunday. My father
     carried the picnic basket."), wait for the save status to settle. Shoot.
  3. `viewer-reading` — desktop 1280×800, DPR 1. Claim as `ruth` (a Viewer of Marjorie's
     journal), open `/feed`, open the first entry (`/read/[id]`). Shoot.
  4. `steward-people` — desktop 1280×800, DPR 1. `page.goto(steward.login_url)`, sign in with
     display name + password (locators from `frontend/src/routes/login/+page.svelte`), open
     `/admin`, wait for the people list. Shoot.
- No assertions beyond the waits. A missing heading fails the run, which is the point.
- Never capture a claim URL, setup code or password on screen. If a screen shows one, pick a
  different moment.

### Step 3 — `just screenshots` recipe
**Model:** sonnet — small edit.

In `justfile`, after `drill-onboarding:`:

```
# Regenerate docs/images/*.png from the fictional demo family (demo_seed) — iPhone 13 at
# DPR 2 and desktop 1280x800 — via playwright.screenshots.config.ts. Re-run after a UI change
# that touches a pictured screen; commit the PNGs. backend/tests/test_docs_structure.py caps
# each at 200 KB.
screenshots: build-web
    cd frontend && rm -rf test-results/shots-data
    cd frontend && npx playwright test --config playwright.screenshots.config.ts
```

### Step 4 — Generate, inspect, wire into the User Guide
**Model:** sonnet — run, look, edit.

- Run `just screenshots`. **Open each PNG with the Read tool** and check: the right screen,
  fictional names only, no token or URL visible, text sharp, nothing mid-animation.
- Sizes: `ls -l docs/images`. If one is over 200 KB, lower that context's `deviceScaleFactor`
  (2 → 1.5) or viewport, then re-run. Never post-process by hand, because the script must
  reproduce the committed files.
- `docs/USER-GUIDE.md`: replace each `<!-- screenshot: NAME -->` with
  `![ALT](images/NAME.png)`. Alt text says what the reader would see, e.g. `![Today's question on
  a phone: "What was your first job?" with a large Answer button](images/journaler-today.png)`
  (use the real question text from the PNG). Keep each phone image modest in width by putting
  it in an HTML `<img src="images/NAME.png" alt="…" width="300">` if the full-width render is
  too tall. The link checker reads `<img>` alt too.

### Step 5 — `backend/tests/test_docs_structure.py` (images)
**Model:** sonnet — small pure test file.

New file `backend/tests/test_docs_structure.py` (phase 5 adds more
tests here):

```python
"""Structural guards on the public docs: image budget and orphan images."""
REPO_ROOT = Path(__file__).resolve().parents[2]
IMAGES = REPO_ROOT / "docs" / "images"
MAX_IMAGE_BYTES = 200 * 1024
EXPECTED_SHOTS = {"journaler-today", "journaler-write", "viewer-reading", "steward-people"}
```
Tests are in the Tests table. Pure file reads, no app fixtures. To find image references, scan
`README.md`, `docs/**/*.md` and `CONTRIBUTING.md` text for `images/NAME.png`.

## Tests
New file: `backend/tests/test_docs_structure.py`. No shared fixtures.

| Test | Setup | Expected |
|---|---|---|
| `test_doc_images_fit_budget` | every `docs/images/*.png` | each `stat().st_size <= MAX_IMAGE_BYTES` (message names file + size) |
| `test_expected_screenshots_exist` | `{p.stem for p in IMAGES.glob("*.png")}` | ⊇ `EXPECTED_SHOTS` |
| `test_no_orphan_images` | each PNG name vs Markdown text | every PNG referenced by ≥1 `.md` |
| `test_images_are_png` | first 8 bytes of each file | `b"\x89PNG\r\n\x1a\n"` (catches a renamed JPEG) |
| (phase 1) `test_repository_markdown_has_no_broken_links` | new `![…](images/…)` links | `[]`; an empty alt would fail here |

## Verification
- `just screenshots` (≈ build-web + one seeded backend + 4 shots; well under 10 minutes).
- `cd backend && uv run pytest tests/test_docs_structure.py tests/test_check_links.py -q`.
- `just lint-docs` → `0 broken links`.
- `just check-fast` once at the end (also runs ESLint/Prettier over the new `.ts` files).
- Re-run check: run `just screenshots` a second time; `git status` shows the four PNGs as
  modified at most, with no new or missing files, and they look the same when opened.
- Isolation check: `cd frontend && npx playwright test --list` (main config) must not list
  `docs-screenshots.shot.ts`.
