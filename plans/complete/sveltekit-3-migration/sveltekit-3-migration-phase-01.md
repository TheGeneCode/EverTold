## Phase Context

Phase 1 of 2. Index: `plans/sveltekit-3-migration/strategy-sveltekit-3-migration.md`. Nothing
prior. This phase makes the codebase kit-3-ready **while still on kit 2.70.4**: `$lib` → `#lib`,
every `resolve()` of a grouped route in route-id form, and one faithful shared `$app/paths`
test fake. No dependency version changes here — that is phase 2.
Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` —
it resumes from its checkpoint.

# Plan: Kit-3-ready on kit 2 (`#lib`, route-id `resolve()`, shared `$app/paths` fake)

## Context

BACKLOG #44: kit 3 removes `$lib` (~1030 imports, ~290 files) and types `resolve()` so that any
argument starting with `/` must be a `RouteId` — `resolve('/find')` fails because the route id is
`/(journaler)/find`. Both replacements already work on kit 2.70 (`#lib` via package.json
`imports`; `RouteIdWithSearchOrHash` in kit 2.70's `resolve` signature), so doing them first
keeps the risky phase 2 small and lets kit 2 prove the mechanical change is behaviour-neutral.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Kit 2 `resolve` signature (accepts route ids + `?search`) | `frontend/node_modules/@sveltejs/kit/types/index.d.ts:3443-3490` |
| Route-id-with-group precedent | `frontend/src/lib/viewer/journalSwitch.ts:18` (`JOURNAL_LIST = '/(viewer)/journals/[id]'`) |
| Existing faithful resolve stub to generalise | `frontend/src/lib/search/searchPage.svelte.test.ts:12-17` |
| Mock-factory shape to keep | `frontend/src/lib/admin/personPage/mocks.ts:18-20` (`appPaths()`) |
| Landing routes (pathnames, keep as-is) | `frontend/src/lib/session.ts:25` (`LandingRoute`), `:71-78` (`SURFACE_ROUTES`) |
| Vitest projects (where a non-test helper under `src/lib/` is fine) | `frontend/vite.config.ts` `test.projects` |

Grouped routes (the only ones whose route id differs from the URL):
`(journaler)`: `about`, `conflicts/[id]`, `entries/[id]`, `entries/[id]/edit`, `export`, `find`,
`home`, `journal`, `questions`, `write`. `(viewer)`: `ask`, `feed`, `journals/[id]`, `read/[id]`,
`search`. Ungrouped (`/`, `/admin/**`, `/login`, `/setup`, `/join`, `/needs-link`,
`/unsubscribe`, `/forgot-password`, `/reset-password`) already are their own route ids.

## Approach

Probe `#lib` on one file first (TypeScript `bundler` resolution, Vite, Vitest and svelte-check
must all accept extensionless `#lib/x` through package.json `imports`), then rewrite every
`$lib` reference with a one-shot Node script. Rewrite grouped-route `resolve()` calls to route
ids, folding the two hand-built query strings into `resolve()` so their `eslint-disable`s go.
`LandingRoute` stays a pathname union (≈30 test assertions use it); a typed `LANDING_ROUTE_ID`
map feeds the four dynamic `resolve()` sites. Finally every `vi.mock('$app/paths')` points at one
shared fake that behaves like kit's `resolve`, because identity stubs would now emit
`/(journaler)/find`. Rejected: `alias: { $lib: 'src/lib' }` (deprecated in kit 3 — defers the
same diff); changing `LandingRoute` to route ids (breaks URL comparisons and every landing test).

## REVISION (2026-11-18) — supersedes Steps 1–2 and the `#lib` specifier form

The Step 1 probe failed: TypeScript `bundler` resolution does not add extensions to an `imports`
wildcard, so extensionless `#lib/x` is unresolvable. `npx sv migrate sveltekit-3 --tasks lib-alias`
solves it by writing **extensioned** specifiers (`#lib/api/auth.ts`). Steps 1–2 are therefore done as:

1. `npx sv migrate sveltekit-3 --tasks lib-alias --no-install --no-git-check --confirm` (frontend/).
   It also runs prerequisite tasks: revert its `@sveltejs/kit`/`adapter-static` bumps in
   `package.json` and its `tsconfig.json` rewrite (`git checkout tsconfig.json`), keeping the
   `imports` block it added.
2. `tsconfig.json`: drop `rewriteRelativeImportExtensions`, add `"allowImportingTsExtensions": true`.
3. The tool misses dynamic `import('#lib/…')` / `vi.mock` / `importActual` specifiers: add `.ts`.
4. `just fmt`; `just lint-web`; `just test-web` (never bare `npx vitest` — it errors on the
   `config` of an undefined runner outside the recipe's environment).

Consequence for later steps: every new `#lib` specifier carries its extension — write
`#lib/testing/appPaths.ts` wherever this plan says `#lib/testing/appPaths`. The sv `paths` task
was tried and rejected (rewrites `resolve('/feed')` → `resolve('feed')` without route groups); Step 4
stays hand-written. Run it in phase 2 on kit 3 only as a cross-check.

## Implementation Steps
**Model profile:** 0 opus · 5 sonnet · 1 haiku

### Step 1 — Add `#lib` subpath imports and probe them
**Model:** sonnet — small config change plus a go/no-go check.

`c:\Users\localuser\dev\evertold\frontend\package.json`: add a top-level key after `"type"`:

```json
"imports": {
	"#lib": "./src/lib",
	"#lib/*": "./src/lib/*"
},
```

Probe before the codemod: in `frontend/src/lib/session.ts` change its two imports to
`'#lib/api/auth'` and `'#lib/api/journals'`, and in `frontend/src/routes/(journaler)/+layout.svelte`
change one `$lib/components/*.svelte` import to `#lib/...`. Then run, from `frontend/`:
`npm run check` and `npx vitest run src/lib/session.test.ts`. Both must pass with no new
diagnostic. **If TypeScript, Vite or Vitest cannot resolve extensionless `#lib/...`, stop the
phase and report** — the fallback (kit 3 `alias`) is a user decision, not this plan's.

### Step 2 — Codemod `$lib` → `#lib`
**Model:** sonnet — scripted, verifier-caught, but needs care over scope.

Write a Node script to the session scratchpad (not the repo; per user-global rule, never inline
a regex containing `\` in a Bash heredoc), e.g. `<scratchpad>/lib-to-hash.mjs`:

```js
import { readFileSync, writeFileSync } from 'node:fs';
const files = readFileSync(0, 'utf8').split('\n').filter(Boolean);
let changed = 0;
for (const file of files) {
	const before = readFileSync(file, 'utf8');
	const after = before.replace(/\$lib(?![\w-])/g, '#lib');
	if (after !== before) { writeFileSync(file, after); changed++; }
}
console.log(`rewrote ${changed} files`);
```

Feed it from the repo root:
`git ls-files frontend/src frontend/e2e frontend/vite.config.ts frontend/README.md README.md docs | grep -v '^docs/BACKLOG.md$' | node <scratchpad>/lib-to-hash.mjs`.
Excluded on purpose: `docs/BACKLOG.md` and `plans/**` (historical record), `node_modules`,
`.svelte-kit`, `build`. This also rewrites comments and `vi.mock('$lib/…')`/`vi.importActual`
specifiers, which is intended. Afterwards `git grep -n '\$lib' -- frontend docs README.md`
must list only `docs/BACKLOG.md` lines (and none in `frontend/`). Then `npm run format` in
`frontend/` (no hand-fixing of whitespace).

### Step 3 — Shared `$app/paths` fake
**Model:** sonnet — new small module modelled on the searchPage stub.

New file `c:\Users\localuser\dev\evertold\frontend\src\lib\testing\appPaths.ts`:

```ts
/**
 * A stand-in for SvelteKit's `resolve` (`$app/paths`) in unit specs that mock that module.
 *
 * Behaves like the real one for this app, which sets no `paths.base`: route groups such as
 * `(journaler)` are dropped, `[param]` segments are filled from `params`, and a `?search` or
 * `#hash` suffix is kept. So a spec asserts the URL a person would actually see (`/find`), not
 * the route id the component passed (`/(journaler)/find`). A missing param throws rather than
 * rendering `undefined` into an href.
 *
 * Use as: `vi.mock('$app/paths', () => import('#lib/testing/appPaths').then((m) => m.appPaths()));`
 */
export function fakeResolve(route: string, params: Record<string, string> = {}): string {
	const cut = route.search(/[?#]/);
	const path = cut === -1 ? route : route.slice(0, cut);
	const suffix = cut === -1 ? '' : route.slice(cut);
	const segments = path
		.split('/')
		.filter((segment) => segment !== '' && !/^\(.+\)$/.test(segment))
		.map((segment) =>
			segment.replace(/\[(\w+)\]/g, (_match, name: string) => {
				const value = params[name];
				if (value === undefined) throw new Error(`fakeResolve: no "${name}" for ${route}`);
				return value;
			})
		);
	return `/${segments.join('/')}${suffix}`;
}

export function appPaths(): { resolve: typeof fakeResolve } {
	return { resolve: fakeResolve };
}
```

New file `c:\Users\localuser\dev\evertold\frontend\src\lib\testing\appPaths.test.ts` (runs in the
`server` Vitest project) — cases in the Tests table below.

### Step 4 — Route-id `resolve()` call sites and `LANDING_ROUTE_ID`
**Model:** sonnet — table-driven rewrite with svelte-check and lint as backstop.

**4a.** `c:\Users\localuser\dev\evertold\frontend\src\lib\session.ts`, after `LandingRoute` (line 25):

```ts
import type { RouteId } from '$app/types';   // with the other imports at the top

/**
 * The SvelteKit route id behind each landing pathname — what `resolve()` takes. The two differ
 * only for routes inside a `(group)`. Kept beside `LandingRoute` rather than replacing it: the
 * pathname is what the rest of the app compares URLs against.
 */
export const LANDING_ROUTE_ID = {
	'/admin': '/admin',
	'/home': '/(journaler)/home',
	'/feed': '/(viewer)/feed',
	'/': '/'
} as const satisfies Record<LandingRoute, RouteId>;
```

Use it at the dynamic sites: `frontend/src/lib/components/ShellSwitch.svelte:32`
`resolve(LANDING_ROUTE_ID[link.route])`; `frontend/src/lib/shell/guard.ts:68`
`resolve(LANDING_ROUTE_ID[landingRouteFor(facts)])`; `frontend/src/routes/+layout.svelte:87`
`resolve(LANDING_ROUTE_ID[to])`. `+layout.svelte:104` (`route.to`: `/setup`|`/login`|`/needs-link`,
ungrouped) and `(viewer)/+layout.svelte:117` (`JOURNAL_LIST`, already a route id) stay.

**4b.** Rewrite literal grouped-route calls. Authoritative list, from `frontend/`:
`grep -rnE "resolve\(['\`]/(about|conflicts|entries|export|find|home|journal|questions|write|ask|feed|journals|read|search)\b" src`.
Rule: insert the group — `'/find'` → `'/(journaler)/find'`, `'/feed'` → `'/(viewer)/feed'`, etc.
Known sites (2026-11-18): `NotificationBell.svelte:167`, `SaveBar.svelte:92`,
`SettingsSheet.svelte:315,327,358`, `TodaysQuestion.svelte:90`,
`routes/(journaler)/+layout.svelte:149,209,231,253,290,314`, `conflicts/[id]/+page.svelte:66,125`,
`entries/[id]/+page.svelte:46`, `find/+page.svelte:22`, `home/+page.svelte:151`,
`journal/+page.svelte:86,135`, `questions/+page.svelte:162`, `write/+page.svelte:28`,
`routes/(viewer)/+layout.svelte:221,271,294`, `read/[id]/+page.svelte:263`, `search/+page.svelte:14`.

**4c.** Fold query strings into `resolve()`:
- `SettingsSheet.svelte:327` `href="{resolve('/journal')}?view=trash"` → `href={resolve('/(journaler)/journal?view=trash')}`.
- `journal/+page.svelte:83-86`: delete the two comment lines and the `eslint-disable-next-line`;
  call `` await goto(resolve(`/(journaler)/find?q=${encodeURIComponent(trimmed)}`)); ``.
- `write/+page.svelte:28` `` const newHref = `${resolve('/write')}?new=1`; `` → inline
  `href={resolve('/(journaler)/write?new=1')}` on the `<a>` at ~line 152, delete `newHref` if
  now unused, and delete the `eslint-disable`/`eslint-enable` comment pair at lines 148-151 and
  159 (keep the explanatory comment above them, lines ~140-147, about the escape hatch).
- `TodaysQuestion.svelte:90`, `questions/+page.svelte:162`: `` resolve(`/(journaler)/write?prompt=${id}`) ``.

Leave `SearchScreen.svelte`'s `eslint-disable`s alone: its `homeHref` is a prop, so the rule
cannot see a `resolve()` whatever kit does.

### Step 5 — Point the plain `$app/paths` mocks at the shared fake
**Model:** haiku — 29 identical one-line replacements, caught by the specs themselves.

Replace, in every `frontend/src/**/*.test.ts`:
- `vi.mock('$app/paths', () => ({ resolve: (path: string) => path }));` (17 files) and
- `vi.mock('$app/paths', () => import('./mocks').then((m) => m.appPaths()));` (12 files, `admin/personPage/`)

with `vi.mock('$app/paths', () => import('#lib/testing/appPaths').then((m) => m.appPaths()));`.
Then delete `appPaths()` from `frontend/src/lib/admin/personPage/mocks.ts:18-20` (now unused).
Find them with `grep -rln "vi.mock('\$app/paths'" src`. Run each touched spec file only.

### Step 6 — Retire the bespoke `$app/paths` stubs
**Model:** sonnet — assertions keyed to each stub's private encoding must be re-expressed.

Switch these to the shared fake (same `vi.mock` line as Step 5), then fix expectations to the
real URL a person would see:
- `src/lib/components/ConflictNotice.svelte.test.ts:12-14`, `NotificationBell.svelte.test.ts:17-20`,
  `reactionSentences.svelte.test.ts:22-24`, `journaler/questionsPage.svelte.test.ts:22-25`,
  `search/searchPage.svelte.test.ts:12-17`, `viewer/askPage/mocks.ts:18` (inside its factory —
  return `appPaths()` from `#lib/testing/appPaths` or spread `fakeResolve`): expected strings
  should already match (`/conflicts/x`, `/read/x`, `/entries/x`, `/write?prompt=x`).
- `viewer/journalSelection.svelte.test.ts:29-32`, `viewer/viewerShell.svelte.test.ts:28-31`:
  these encode `${path}:${id}`; update every assertion to the resolved URL, e.g.
  `'/(viewer)/journals/[id]:j2'` → `'/journals/j2'`, `'/(viewer)/feed'`-style hrefs → `'/feed'`.
  Do not weaken an assertion to `expect.any(String)`.

## Tests

Shared fake: `frontend/src/lib/testing/appPaths.ts`.

| Test (`appPaths.test.ts`) | Setup | Expected |
|---|---|---|
| strips a route group | `fakeResolve('/(journaler)/find')` | `'/find'` |
| fills a param inside a group | `fakeResolve('/(viewer)/read/[id]', { id: 'e1' })` | `'/read/e1'` |
| keeps search and hash | `fakeResolve('/(journaler)/write?prompt=p1')`; `'/(journaler)/journal#top'` | `'/write?prompt=p1'`; `'/journal#top'` |
| root stays root | `fakeResolve('/')` | `'/'` |
| ungrouped admin route unchanged | `fakeResolve('/admin/people/[id]', { id: 'x' })` | `'/admin/people/x'` |
| missing param throws | `fakeResolve('/(viewer)/read/[id]')` | throws `/no "id"/` |
| `?` inside a param value is not split | `fakeResolve('/(viewer)/read/[id]', { id: 'a?b' })` | `'/read/a?b'` |

| Test (`session.test.ts`, new `describe('LANDING_ROUTE_ID')`) | Setup | Expected |
|---|---|---|
| every landing route id resolves to its own pathname | for each `[pathname, id]` of `Object.entries(LANDING_ROUTE_ID)` | `fakeResolve(id) === pathname` |
| covers every landing route | keys of `LANDING_ROUTE_ID` vs `Object.values(SURFACE_ROUTES).map(r => r.route)` plus `'/'` | same set |

Existing specs that now exercise the rewritten sites through the shared fake:
`viewerShell.svelte.test.ts`, `journalSelection.svelte.test.ts`, `questionsPage.svelte.test.ts`,
`NotificationBell.svelte.test.ts`, `adminShell.svelte.test.ts`.

## Verification

From the repo root:

- `just check-fast` — lint at `--max-warnings 0` (catches a now-unused `eslint-disable`),
  `svelte-check` (catches an unresolved `#lib` import or a non-route-id `resolve()`), both unit suites.
- `just check-e2e-smoke multi-role.spec.ts shell-guard.spec.ts journaler-prompts.spec.ts journaler-write.spec.ts journaler-trash.spec.ts search.spec.ts viewer-landing.spec.ts`
  — real kit `resolve()` on every rewritten link: tab bars, landing redirect, `?prompt=`,
  `?new=1`, `?view=trash`, `/find?q=`.
- `just test-matrix-fast` — every shell's header/tab-bar links changed.
- Smoke intent: `git grep -n '\$lib' -- frontend` prints nothing; `git grep -nE "resolve\('/(find|home|write|journal|feed|ask|search|questions|about|export)'" -- frontend/src` prints nothing.
