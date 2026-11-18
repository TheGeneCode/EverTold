## Notes for future plans (from phase 1)

- Every `#lib` specifier carries its extension (`#lib/x/y.ts`; `.svelte` for components): TypeScript
  `bundler` resolution does not extend `imports` wildcards. Phase 1 added
  `allowImportingTsExtensions` and removed `rewriteRelativeImportExtensions` in `tsconfig.json`;
  `sv migrate`'s tsconfig task (extend `$app/tsconfig`) also flags the latter — keep it removed.
- `sv migrate sveltekit-3 --tasks lib-alias` already ran in phase 1. Its prerequisite tasks
  (`package-json`, `tsconfig`) are what phase 2 needs; its `paths` task rewrites `resolve('/feed')` →
  `resolve('feed')` without route groups — do not run it over the hand-written route ids; use it only
  as a cross-check.
- Run unit tests via `just test-web`; bare `npx vitest` fails with `reading 'config'` here.
- Playwright browsers must match the pinned version: `npx playwright install chromium webkit`.

## Phase Context

Phase 2 of 2. Index: `plans/sveltekit-3-migration/strategy-sveltekit-3-migration.md`. Phase 1
moved every `$lib` import to `#lib` (package.json `imports`), rewrote every grouped-route
`resolve()` into route-id form (`'/(journaler)/find'`, `LANDING_ROUTE_ID` in
`frontend/src/lib/session.ts`), and pointed every `vi.mock('$app/paths')` at
`frontend/src/lib/testing/appPaths.ts` — all on kit 2.70.4. This phase bumps to kit 3, moves the
tsconfig parent, rewrites the service worker onto `$app/manifest`/`$app/env`, and closes BACKLOG #44.
Run after `sveltekit-3-migration-phase-01.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes
from its checkpoint.

# Plan: Bump to SvelteKit 3

## Context

Dependabot alerts 25 (`cookie` <0.7.0 via kit 2), 46, 47, 54, 56 (`@sveltejs/kit` <3.0.0 /
<=3.1.0) are fixed only in kit 3. With phase 1 done, the remaining kit 3 breaks are the
tsconfig parent moving to `node_modules/$app/tsconfig.json` and `$service-worker` being removed —
the latter is the offline app-shell cache that lets an installed Evertold open with no network,
so it is verified against built output and the offline e2e specs, not only unit tests.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Service worker | `frontend/src/service-worker.ts` (imports `build, files, version` from `$service-worker`, line 4; `PRECACHE`, line 28) |
| Its spec | `frontend/src/service-worker.test.ts` (`vi.mock('$service-worker')` lines 16-20; precache assertion ~line 188; dev-mode comment ~line 386) |
| Kit 3 manifest module | `$app/manifest`: `immutable`, `assets`, `prerendered: Array<{ path: string }>`, paths **relative to `paths.base`** (no leading slash); `immutable`/`prerendered` empty in dev |
| Kit 3 env module | `$app/env`: `version` (= `config.version.name`, same value `$service-worker` gave), `dev`, `browser`, `building` |
| Kit config (no `paths.base` set) | `frontend/vite.config.ts` `sveltekit({ adapter: adapter({ fallback: 'index.html' }), csp, compilerOptions })` — unchanged by kit 3 / adapter-static 4 |
| Current generated include/exclude (parity target) | `frontend/.svelte-kit/tsconfig.json` before deleting it — see Step 2 |
| CI note to update | `.github/workflows/ci.yml:73-74` |

## Approach

Bump both packages, delete the stale `.svelte-kit/` (it masks the tsconfig break that CI sees),
and make `frontend/tsconfig.json` extend `$app/tsconfig` while owning an `include`/`exclude`
that reproduces today's checked file set exactly — no widening into `e2e/` or root config files,
which would surface unrelated errors. Rewrite the service worker's three imports and map the
`{ path }` manifest entries to root-relative URLs, keeping every existing spec expectation
unchanged so the spec proves the URLs the cache stores did not move. Anything kit 3 breaks
beyond BACKLOG #44's list is reported, not fixed. Rejected: moving the worker into
`src/service-worker/` with its own `$app/tsconfig/service-worker` (churn, no defect).

## Implementation Steps
**Model profile:** 1 opus · 4 sonnet · 0 haiku

### Step 1 — Bump kit and adapter-static
**Model:** sonnet — package manager commands plus a dependency check.

Before anything, save the parity list: from `frontend/`, copy `include` and `exclude` out of
`.svelte-kit/tsconfig.json` into the scratchpad (kit 2.70.4 currently generates: include
`ambient.d.ts`, `env.d.ts`, `non-ambient.d.ts`, `./types/**/$types.d.ts`, `../vite.config.{js,ts}`,
`../src/**/*.{js,ts,svelte}`, `../test(s)/**/*.{js,ts,svelte}`; exclude `../node_modules/**`,
`../src/service-worker.{js,ts,d.ts}`, `../src/service-worker/**/*.{js,ts,d.ts}`).

Then from `frontend/`:
`npm install -D @sveltejs/kit@^3.3.1 @sveltejs/adapter-static@^4.0.1`,
`rm -rf .svelte-kit`, `npx svelte-kit sync`.
Confirm: `package.json` devDependencies read `"@sveltejs/kit": "^3.3.1"`,
`"@sveltejs/adapter-static": "^4.0.1"`; `npm ls cookie` shows no `cookie` below 0.7.0;
`node_modules/$app/tsconfig.json` exists. Peers already satisfied (vite ^8.3.8,
svelte ^5.57.3, typescript ^6.0.3, vite-plugin-svelte ^7.3.1) — do not bump them.

### Step 2 — `frontend/tsconfig.json` on `$app/tsconfig`
**Model:** sonnet — config with an explicit parity rule.

Read `node_modules/$app/tsconfig.json` and `ls .svelte-kit` first. Replace
`c:\Users\localuser\dev\evertold\frontend\tsconfig.json` with (keep every `compilerOptions` key and
value exactly as today):

```jsonc
{
	"extends": "$app/tsconfig",
	"compilerOptions": {
		"rewriteRelativeImportExtensions": true,
		"allowJs": true,
		"checkJs": true,
		"esModuleInterop": true,
		"forceConsistentCasingInFileNames": true,
		"resolveJsonModule": true,
		"skipLibCheck": true,
		"sourceMap": true,
		"strict": true,
		"moduleResolution": "bundler"
	},
	// Kit 3 writes the parent config to node_modules/$app/tsconfig.json and leaves include/exclude
	// to us (https://svelte.dev/docs/kit/configuration#typescript). This list reproduces what kit 2
	// generated, so the checked file set did not change with the upgrade. The service worker stays
	// excluded as before; service-worker.test.ts still pulls it in through its import.
	"include": ["src/**/*.js", "src/**/*.ts", "src/**/*.svelte", "vite.config.ts"],
	"exclude": ["node_modules/**", "src/service-worker.ts", "src/service-worker/**"]
}
```

Parity rule: if the generated parent lists any `.d.ts` in its own `include`/`files`, or
`.svelte-kit/` still contains `ambient.d.ts` / `non-ambient.d.ts` / `types/`, add those entries
to `include` rewritten relative to `frontend/` (e.g. `.svelte-kit/ambient.d.ts`,
`.svelte-kit/types/**/$types.d.ts`) — a child `include` replaces the parent's. Update the
trailing kit-2 comment block (it points at `$lib` and the old generated config). If
`npx svelte-kit sync` prints a `tsconfig_invalid` warning, fix it inside this file only.

### Step 3 — Service worker onto `$app/manifest` / `$app/env`
**Model:** opus — the offline shell cache; a wrong URL shape fails silently (install rejects or caches nothing) and only an offline device notices.

File `c:\Users\localuser\dev\evertold\frontend\src\service-worker.ts`. Kit 3 removed the
`$service-worker` virtual module (build error `module_removed_service_worker`). Replace line 4
`import { build, files, version } from '$service-worker';` with:

```ts
import { version } from '$app/env';
import { assets, immutable } from '$app/manifest';
```

Replace the `PRECACHE` block (doc comment + `const PRECACHE = ['/', ...build, ...files];`, ~lines 23-28) with:

```ts
/**
 * `$app/manifest` paths are relative to `paths.base`, which this app never sets (see the
 * `sveltekit()` options in `vite.config.ts`), so the root-relative URL is just `/` + path.
 * `prerendered` is deliberately absent: nothing is prerendered (`+layout.ts` sets
 * `prerender = false`).
 */
const rootRelative = ({ path }: { path: string }): string => `/${path}`;

/**
 * `'/'` is added by hand: this is an SPA with `fallback: 'index.html'` and nothing
 * prerendered, so the shell HTML appears in neither `immutable` nor `assets` — and without it
 * here the offline navigation fallback below would have nothing to serve.
 */
const PRECACHE = ['/', ...immutable.map(rootRelative), ...assets.map(rootRelative)];
```

Keep `CACHE = \`evertold-${version}\`` and every handler unchanged; keep the `import.meta.env.DEV`
guards and the two `/// <reference>` lines. Update prose that names `$service-worker` (the
`install` comment's "`version` (see below)" stays true; adjust any wording naming `build`/`files`).

File `c:\Users\localuser\dev\evertold\frontend\src\service-worker.test.ts`: replace the
`vi.mock('$service-worker', …)` block (lines 16-20) with

```ts
vi.mock('$app/manifest', () => ({
	immutable: [{ path: '_app/immutable/entry.js' }],
	assets: [{ path: 'favicon.svg' }, { path: 'icons/icon-192.png' }],
	prerendered: [],
	routes: []
}));
vi.mock('$app/env', () => ({ version: 'test-version', dev: false, browser: true, building: false }));
```

Do **not** change the precache assertion (~line 188): it must still expect exactly
`'/'`, `'/_app/immutable/entry.js'`, `'/favicon.svg'`, `'/icons/icon-192.png'` — that is the proof
the stored URLs did not move. Update the header comment (lines 3-14) and the ~line 386 comment
to name `$app/manifest`/`$app/env` instead of `$service-worker`.

Then verify against real output, from `frontend/`: `npm run build`, then
`grep -o '"_app/immutable[^"]*"' build/service-worker.js | head -3` and
`grep -c '"/_app/immutable' build/service-worker.js`. Expected: the first prints base-relative
paths with **no** leading slash, the second prints `0` before mapping is applied at runtime. If
the build instead emits paths that already start with `/`, change `rootRelative` to return
`path` unchanged and say so in the report — never ship a `//_app/...` URL. Also check whether
`service-worker.js` itself appears in `assets`; if so, filter it out of `PRECACHE`
(`kit 2`'s `files` never listed it) and add a test row for it.

### Step 4 — Residual check and lint
**Model:** sonnet — run, read, fix only what is in scope.

From `frontend/`: `npm run check` then `npm run lint`. Expected: zero errors and zero warnings,
because phase 1 already removed the BACKLOG #44 categories (`$lib`, plain grouped paths in
`resolve()`, the `journal/+page.svelte` `eslint-disable`). If anything remains:
- a `resolve()`/`goto` type error → same rule as phase 1 Step 4 (insert the route group;
  `LANDING_ROUTE_ID` for `LandingRoute` values);
- an `eslint-disable` reported unused → delete it;
- **anything else** kit 3 or adapter-static 4 surfaces (removed config option, removed export,
  runtime warning in `npm run build`) → stop and report it with the exact message; do not
  expand the fix into another subsystem.

### Step 5 — Docs, CI note, BACKLOG
**Model:** sonnet — prose edits with exact targets.

- `c:\Users\localuser\dev\evertold\docs\ARCHITECTURE.md` ~line 315: "`$service-worker` already
  supplies the exact precache…" → name `immutable`/`assets` from `$app/manifest` and `version`
  from `$app/env`, and that paths are base-relative and mapped to root-relative.
- `c:\Users\localuser\dev\evertold\.github\workflows\ci.yml:73-74` comment: `svelte-kit sync` now
  generates `node_modules/$app/tsconfig.json` (the parent `frontend/tsconfig.json` extends) as
  well as `./.svelte-kit` types. First `grep -n "svelte-kit" backend/tests/test_ci_workflow.py`;
  if that test pins the comment text, update it in the same change.
- `c:\Users\localuser\dev\evertold\docs\BACKLOG.md`: delete the `### 44.` section from `## Open`, and
  add a closing paragraph at the top of `## Closed` in the file's style: item 44 closed — kit
  `^3.3.1` / adapter-static `^4.0.1`; `$lib` → `#lib` (package.json `imports`); grouped routes
  resolved by route id (`LANDING_ROUTE_ID` in `frontend/src/lib/session.ts`); unit specs mock
  `$app/paths` through `frontend/src/lib/testing/appPaths.ts`; `frontend/tsconfig.json` extends
  `$app/tsconfig` and owns include/exclude; `src/service-worker.ts` precaches from
  `$app/manifest`; Dependabot PR #18 was already closed; alerts 25/46/47/54/56 close on merge
  (fixed 2026-11-18 or the actual date). "Next issue number" stays 45.

## Tests

Shared fixtures: the fake globals at the top of `frontend/src/service-worker.test.ts`.

| Test | Setup | Expected |
|---|---|---|
| precaches the shell, build output, and static files (existing, unchanged) | `$app/manifest` mock above, dispatch `install` | `addAll` gets `['/', '/_app/immutable/entry.js', '/favicon.svg', '/icons/icon-192.png']` |
| cache name comes from `$app/env` version (existing "deletes caches from older versions…", unchanged) | `version: 'test-version'` | live cache `evertold-test-version`, old one deleted |
| no double slash in precache URLs (new) | same `install` dispatch | no `addAll` URL matches `/^\/\//` |
| empty manifest still precaches the shell (new) | `vi.doMock('$app/manifest', …)` with `immutable: []`, `assets: []`, re-import via `vi.resetModules()` in its own `describe` | `addAll` gets exactly `['/']` |
| dev mode still skips install/fetch (existing ~line 386 block) | unchanged | unchanged |

## Verification

From the repo root:

- `just check-fast`
- `just check-e2e-smoke offline.spec.ts search-offline.spec.ts pwa.spec.ts multi-role.spec.ts shell-guard.spec.ts journaler-prompts.spec.ts journaler-write.spec.ts journaler-trash.spec.ts search.spec.ts viewer-landing.spec.ts`
  — `offline.spec.ts` / `search-offline.spec.ts` / `pwa.spec.ts` drive the real built service
  worker (the recipe runs `build-web` first); the rest cover kit 3's runtime `resolve()`/`goto`.
- `just test-matrix-fast` — the kit runtime changed under every shell.
- Smoke intent: `npm run build` in `frontend/` succeeds with no `module_removed_*` or
  `tsconfig_invalid` output; `frontend/build/index.html` and `frontend/build/service-worker.js`
  exist; `cd frontend && npm audit` lists no `@sveltejs/kit` or `cookie` advisory.
- Human, before push: `just check-full`. After merge: `gh api repos/{owner}/{repo}/dependabot/alerts --jq '.[] | select(.state=="open") | .number'` no longer lists 25, 46, 47, 54, 56.
