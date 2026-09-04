# Plan: Walking Skeleton — Phase 2: Frontend skeleton

## Phase Context

Phase 2 of 4. Phase 1 delivered the backend with `/api/health` and the root justfile.
This phase adds the SvelteKit adapter-static SPA with Tailwind v4 UX tokens, a placeholder
page that renders the health data through the Vite dev proxy, and Vitest units.
Run after `walking-skeleton-phase-01.md` is complete and all its tests pass. Strategy:
`plans/scaffolding/strategy-walking-skeleton.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

The SPA must exist in its final production shape (static build, no SSR) from day one, with
the elder-first design tokens baked into Tailwind so every later screen inherits them. The
placeholder page is the frontend half of the vertical slice: it fetches `/api/health` and
displays version + WAL status.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| UX token values (binding) | `docs/UX-PRINCIPLES.md` §1 (18–20px type, ≥1.5 line-height), §4 (48/56px targets) |
| Backend health shape | `backend/src/evertold/api/health.py` — `HealthReport` (mirror field-for-field in TS) |
| Central-copy rule | `CLAUDE.md` frontend standards — all user-facing copy in a strings module |
| Task recipes to extend | `justfile` (phase 1) |

## Approach

Generate with the official CLI — `npx sv create` emits current ESLint 9 flat config,
Prettier, Vitest, and Tailwind v4 wiring that would be drift-prone to hand-roll — then
convert to SPA mode: swap in `@sveltejs/adapter-static` with `fallback: 'index.html'` and
disable SSR/prerender in the root layout (with prerendering fully off, `index.html` as
fallback is safe and keeps the phase-3 FastAPI fallback trivial). Tokens go in `app.css`
via `@theme` (Tailwind v4 is CSS-first; there is no `tailwind.config.js`). Display logic
lives in a pure `describeHealth()` in `src/lib/health.ts` so Vitest has a real unit to
test without DOM or network. Playwright is deliberately deferred to phase 3 (it must run
against the built app served by FastAPI).

## Implementation Steps

### Step 1 — Generate the SvelteKit project
**Model:** opus — interactive-generator flags and add-on selection need judgment if the CLI
prompts differ from expectations.
From repo root run:

```
npx sv create frontend --template minimal --types ts --no-install
```

then from `frontend/`:

```
npx sv add eslint prettier vitest tailwindcss --no-install
npm install
npm install -D @sveltejs/adapter-static
```

(If the installed `sv` version wants different flag spellings, keep the intent: minimal
TypeScript template + eslint + prettier + vitest + tailwindcss add-ons, then
adapter-static as a dev dep.) Verify `tsconfig.json` has `"strict": true` (sv default) —
if not, set it. Verify `vite.config.ts` contains `tailwindcss()` before `sveltekit()` in
`plugins`.

### Step 2 — SPA mode
**Model:** sonnet — small, fully specified config edits with a build backstop.
Edit `frontend/svelte.config.js`: replace the adapter import with
`import adapter from '@sveltejs/adapter-static';` and configure:

```js
kit: {
    adapter: adapter({ fallback: 'index.html' })
}
```

Create `frontend/src/routes/+layout.ts`:

```ts
export const ssr = false;
export const prerender = false;
```

Verify `npm run build` emits `frontend/build/index.html` plus `_app/` assets.

### Step 3 — Vite dev proxy
**Model:** sonnet — one config block, verified by the dev-mode smoke check.
Edit `frontend/vite.config.ts`, add to `defineConfig`:

```ts
server: {
    proxy: {
        '/api': 'http://localhost:8000'
    }
}
```

### Step 4 — Tailwind UX tokens
**Model:** opus — these tokens encode binding UX invariants; wrong values propagate to
every future screen.
Edit `frontend/src/app.css` (created by the tailwind add-on) to:

```css
@import 'tailwindcss';

@theme {
    /* UX-PRINCIPLES §1: base body 18–20px, line-height ≥ 1.5 */
    --text-base: 1.125rem;
    --text-base--line-height: 1.6;
    --text-lg: 1.25rem;
    --text-lg--line-height: 1.6;
    /* XL text toggle target size (§1) */
    --text-xl: 1.375rem;
    --text-xl--line-height: 1.5;
    --text-2xl: 1.5rem;
    --text-2xl--line-height: 1.4;

    /* UX-PRINCIPLES §4: touch targets ≥48px; primary actions ≥56px */
    --spacing-touch: 3rem;
    --spacing-touch-lg: 3.5rem;
}

@layer base {
    html {
        font-size: 100%;
        /* never lock font size — respect OS scaling (§1) */
    }
    body {
        @apply text-base;
    }
}
```

This yields utilities like `min-h-touch`, `h-touch-lg`, `text-base` at 18px. Confirm the
root `+layout.svelte` imports `app.css` (sv add does this; keep it).

### Step 5 — Strings module + health lib
**Model:** sonnet — new files, fully specified, Vitest-backstopped.
Create `frontend/src/lib/strings.ts`:

```ts
// All user-facing copy lives here (CLAUDE.md frontend standards; eases future i18n).
export const strings = {
    appName: 'Evertold',
    health: {
        loading: 'Checking the connection…',
        connected: (version: string) => `Connected — Evertold v${version}`,
        databaseOk: 'Your memories are stored safely.',
        databaseWarn: 'The database is reachable but not in its safest mode.',
        error: 'We could not reach Evertold right now. Please try again in a moment.'
    }
} as const;
```

Create `frontend/src/lib/health.ts`:

```ts
import { strings } from '$lib/strings';

export interface DatabaseHealth {
    connected: boolean;
    journal_mode: string;
}

export interface HealthReport {
    status: string;
    version: string;
    database: DatabaseHealth;
}

export interface HealthView {
    headline: string;
    detail: string;
    ok: boolean;
}

export function describeHealth(report: HealthReport): HealthView {
    const walActive = report.database.connected && report.database.journal_mode === 'wal';
    return {
        headline: strings.health.connected(report.version),
        detail: walActive ? strings.health.databaseOk : strings.health.databaseWarn,
        ok: report.status === 'ok' && walActive
    };
}

export async function fetchHealth(fetchFn: typeof fetch = fetch): Promise<HealthReport> {
    const response = await fetchFn('/api/health');
    if (!response.ok) {
        throw new Error(`health request failed: ${response.status}`);
    }
    return (await response.json()) as HealthReport;
}
```

### Step 6 — Placeholder page
**Model:** sonnet — single component, spec below, e2e-verified in phase 3.
Replace `frontend/src/routes/+page.svelte`:

```svelte
<script lang="ts">
    import { fetchHealth, describeHealth, type HealthView } from '$lib/health';
    import { strings } from '$lib/strings';

    let view = $state<HealthView | null>(null);
    let failed = $state(false);

    $effect(() => {
        fetchHealth()
            .then((report) => (view = describeHealth(report)))
            .catch(() => (failed = true));
    });
</script>

<main class="mx-auto flex min-h-screen max-w-xl flex-col items-center justify-center gap-6 p-6">
    <h1 class="text-2xl font-semibold">{strings.appName}</h1>
    {#if failed}
        <p data-testid="health-error">{strings.health.error}</p>
    {:else if view === null}
        <p data-testid="health-loading">{strings.health.loading}</p>
    {:else}
        <p data-testid="health-headline">{view.headline}</p>
        <p data-testid="health-detail">{view.detail}</p>
        <button class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white">
            Placeholder action
        </button>
    {/if}
</main>
```

(Svelte 5 runes; the button exists solely to exercise the `touch-lg` token.)

### Step 7 — Vitest units
**Model:** haiku — mechanical test generation straight from the Tests table, caught by
`npm run test:unit`.
Create `frontend/src/lib/health.test.ts` with the cases in the Tests table, using the
Vitest setup `sv add vitest` produced (plain node environment is fine — `describeHealth`
is pure; for `fetchHealth` pass a stubbed `fetchFn`).

### Step 8 — Justfile + .gitignore extensions
**Model:** haiku — mechanical config append, verified by running the recipes.
Append to root `justfile`:

```just
# Run the SPA dev server (Vite, proxies /api to :8000)
dev-web:
    cd frontend && npm run dev

# Frontend unit tests
test-web:
    cd frontend && npm run test:unit -- --run

# Frontend lint + format check + typecheck
lint-web:
    cd frontend && npm run lint && npm run check

# Build the SPA to frontend/build
build-web:
    cd frontend && npm run build

# Install everything
setup:
    cd backend && uv sync
    cd frontend && npm install
```

(Replace the phase-1 `setup` recipe with the two-line version; update `check` to
`check: lint-api test-api lint-web test-web`.) Append to `.gitignore` under the Node
section: `test-results/` and `playwright-report/` (used in phase 3).

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `describeHealth marks wal healthy` | report `{status:'ok', version:'0.1.0', database:{connected:true, journal_mode:'wal'}}` | `ok === true`, headline contains `0.1.0`, detail === `strings.health.databaseOk` |
| `describeHealth flags non-wal journal mode` | same but `journal_mode:'delete'` | `ok === false`, detail === `strings.health.databaseWarn` |
| `describeHealth flags disconnected db` | `connected:false`, `journal_mode:'wal'` | `ok === false` |
| `fetchHealth throws on non-2xx` | stub `fetchFn` returning `{ok:false, status:503}` | rejects with message containing `503` |
| `fetchHealth parses payload` | stub returning ok response with a valid JSON body | resolves to the typed report |

Fixtures: none shared; each test builds its literal report (see `health.test.ts`).

## Verification

```
cd frontend && npm run lint          # ESLint + Prettier clean
cd frontend && npm run check         # svelte-check / tsc strict: 0 errors
cd frontend && npm run test:unit -- --run   # 5 passed
cd frontend && npm run build         # emits build/index.html (SPA fallback)
just check                           # full gate incl. phase-1 backend
```

Manual smoke: `just dev-api` + `just dev-web`, open http://localhost:5173 → page shows
"Connected — Evertold v0.1.0" and the safe-storage line (proxy working).
Hand off to qa-boundary-tester per workflow before commit.
