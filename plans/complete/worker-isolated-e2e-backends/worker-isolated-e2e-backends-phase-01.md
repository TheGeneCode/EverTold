# Plan: Per-worker backends and the fixture that addresses them

## Phase Context

Phase 1 of 2. Nothing precedes this phase. It replaces the single shared uvicorn/SQLite e2e
backend with one backend per Playwright worker, lifts `workers` off its cap, and routes every
spec's `baseURL` at the worker's own instance. Phase 2
(`worker-isolated-e2e-backends-phase-02.md`) then measures the result over three full
`just test-e2e` runs and closes out `docs/TEST-PERFORMANCE.md` §T3.

Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan` — it resumes
from its checkpoint. Index: `plans/worker-isolated-e2e-backends/strategy-worker-isolated-e2e-backends.md`.

## Context

`frontend/playwright.config.ts:157-221` boots one uvicorn on port 8173 with one
`EVERTOLD_DATA_DIR`, and `workers` is pinned to `process.env.CI ? 1 : 2` because everything
past that thrashes one SQLite file (`playwright.config.ts:70-89`). The cap was tuned at 193
tests; `test-e2e` is now 290 tests / 15m18s, and the measured run still failed inside a shared
helper (`e2e/viewer.ts:120`) rather than on what `reactions.spec.ts:141` asserts. Give each
worker its own port, its own data directory and its own backend process, and the contention
class of failure disappears — leaving `docs/BACKLOG.md` #18's genuine product race visible
instead of buried in noise.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Current single-instance `webServer` env (every var + its rationale comment) | `frontend/playwright.config.ts:157-221` |
| Digest-window computation for `email-digest.spec.ts` | `frontend/playwright.config.ts:16-25` |
| Chromium channel workaround, `auditOnly`, `playwrightOnly` testMatch | `frontend/playwright.config.ts:31-64` |
| Bootstrap POST + "409 is success too" rule | `frontend/e2e/global-setup.ts` |
| Font-scale helpers the new fixtures sit beside | `frontend/e2e/fixtures.ts:40-100` |
| Drill origin + its `isOnOrigin` assertion | `frontend/playwright.drill.config.ts:11`, `frontend/e2e/onboarding-drill.spec.ts:6,98` |
| Vitest-over-e2e-helpers pattern (`server` project, `e2e/*.test.ts`) | `frontend/e2e/urls.test.ts`, `frontend/vite.config.ts:57-75` |
| Recipe bodies are free to change; only names/deps are pinned | `backend/tests/test_ci_workflow.py:62-78,414-467` |

## Approach

One module, `frontend/e2e/instances.ts`, owns the instance table: how many workers, which port
and data directory each gets, the uvicorn command, and the shared backend env. Both Playwright
configs and `global-setup.ts` import it, so the worker count, the `webServer` array and the
bootstrap list cannot drift apart. `frontend/e2e/fixtures.ts` gains a worker-scoped
`instanceOrigin` fixture (indexed by `workerInfo.parallelIndex`) and overrides the built-in
`baseURL` option from it — which is what reaches the `page` fixture, every manual
`browser.newContext()`, and the `request` fixture alike. That override only applies to specs
importing `test` from `./fixtures`, so all 30 specs still importing it from `@playwright/test`
move over, and a Vitest guard keeps them there.

Rejected: a per-worker bootstrap fixture (would have to thread through every `Page`-taking
helper for no gain once each worker owns its server — see the index's *Bootstrap* section);
setting `PLAYWRIGHT_TEST_BASE_URL` per worker (process-wide, and the config is loaded before
workers exist); one project per worker (projects do not map onto workers).

`use.baseURL` is deliberately **not** set in the main config. A spec that slips past the guard
then fails loudly on the first relative `goto` instead of silently sharing worker 0's backend.

## Implementation Steps

**Model profile:** 1 opus · 6 sonnet · 1 haiku

### Step 1 — `frontend/e2e/instances.ts` (new)
**Model:** sonnet — a new file fully specified below, modelled on the config it is extracted from.

Create `C:\Users\localuser\dev\evertold\frontend\e2e\instances.ts`:

```ts
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const here = path.dirname(fileURLToPath(import.meta.url));
/** `frontend/` — one level up from `e2e/`. */
const frontend = path.join(here, '..');

/**
 * One backend instance per Playwright worker: its own port, its own origin, its own
 * `EVERTOLD_DATA_DIR`.
 *
 * Worker N talks to `INSTANCES[N]` (see `fixtures.ts`'s `instanceOrigin`), so this table, the
 * config's `workers`, and the config's `webServer` array must all be built from the same list —
 * `global-setup.ts` refuses the run if they disagree.
 */
export interface Instance {
	/** Matches `workerInfo.parallelIndex`. */
	readonly index: number;
	readonly port: number;
	readonly origin: string;
	readonly dataDir: string;
}

/**
 * 8180 and up, deliberately clear of 8173 (the port the single shared instance used before this
 * split) and 8174 (the drill). `reuseExistingServer: false` means a stale uvicorn on an old port
 * fails the run loudly instead of quietly serving it.
 */
export const PORT_BASE = 8180;

/**
 * How many backends to boot, which is also how many Playwright workers may run.
 *
 * The old cap (`CI ? 1 : 2`) existed because every worker shared one uvicorn and one SQLite
 * file; with an instance each, the browsers are the cost again rather than the server. 6 on the
 * 16-core dev box: each worker is one browser plus one uvicorn, so 6 leaves headroom for the
 * Node runner itself. CI stays at 1 — a private repo's `ubuntu-latest` is 2 vCPUs *in total*,
 * and giving each worker its own backend does not create vCPUs.
 *
 * `E2E_WORKERS` overrides both, which is what lets `just check-e2e-smoke` boot 2 backends for a
 * two-spec run instead of 6 (Playwright sets its `webServer` plugins up sequentially, so every
 * extra instance is startup time the smoke tier does not get back).
 */
export const WORKERS = Number(process.env.E2E_WORKERS ?? (process.env.CI ? 1 : 6));

/** The built SPA uvicorn serves — the production shape, not the Vite dev server. */
export const STATIC_DIR = path.join(frontend, 'build');

/**
 * Under `test-results/` on purpose: Playwright clears its `outputDir` before the `webServer`
 * plugins boot, so each run starts on a fresh database, and "delete it to exercise `/setup`
 * again" still means what `global-setup.ts` says it means.
 */
export function dataDirFor(name: string): string {
	return path.join(frontend, 'test-results', name);
}

export function makeInstance(index: number, port: number, dataDirName: string): Instance {
	return {
		index,
		port,
		origin: `http://127.0.0.1:${port}`,
		dataDir: dataDirFor(dataDirName)
	};
}

export const INSTANCES: readonly Instance[] = Array.from({ length: WORKERS }, (_unused, index) =>
	makeInstance(index, PORT_BASE + index, `e2e-data-${index}`)
);

/** Mutable by design: this is what the configs hand to the `instanceOrigins` worker option. */
export const ORIGINS: string[] = INSTANCES.map((instance) => instance.origin);

/**
 * Migrate before serving, exactly as `scripts/entrypoint.sh` does in production. Without the
 * migration the instance runs on an empty database: health degrades to a null `schema_revision`
 * and no entry-driven scenario has tables at all.
 */
export function backendCommand(port: number): string {
	return (
		'uv run --project ../backend alembic -c ../backend/alembic.ini upgrade head && ' +
		`uv run --project ../backend uvicorn evertold.main:app --port ${port}`
	);
}

/**
 * The env every e2e backend needs, whichever config booted it. The mail/digest/dev-seed block is
 * the main suite's alone and stays in `playwright.config.ts`.
 */
export function backendEnv(instance: Instance): Record<string, string> {
	return {
		EVERTOLD_STATIC_DIR: STATIC_DIR,
		EVERTOLD_DATA_DIR: instance.dataDir,
		// Without this the backend falls back to its default (localhost:8000) and every claim
		// link it mints points at a port nothing is listening on. Per instance, so a link minted
		// by worker 3's backend opens on worker 3's backend.
		EVERTOLD_PUBLIC_BASE_URL: instance.origin,
		// The suite runs over plain http. Chromium treats 127.0.0.1 as a secure context and keeps
		// a `Secure` cookie anyway, but WebKit — which is what the mobile-iphone project runs —
		// does not, so the session cookie was silently dropped and every signed-in assertion
		// failed there for a reason that had nothing to do with the product. The `Secure`
		// attribute itself is pinned in backend/tests.
		EVERTOLD_COOKIE_SECURE: '0',
		// The rate limiter buckets by `request.client.host` (backend/src/evertold/auth/
		// ratelimit.py) — correct in production, where that is one family's real address, but
		// here every worker runs from 127.0.0.1. One bucket per instance now rather than one for
		// the whole run, but the production defaults (10/hour login and claim, 30/hour
		// unsubscribe) are still sized for a family, not for a suite that signs in, claims and
		// visits /unsubscribe dozens of times. Raised for these servers only; the defaults and
		// their production behaviour are untouched and covered in backend/tests.
		EVERTOLD_LOGIN_ATTEMPTS_PER_HOUR: '500',
		EVERTOLD_CLAIM_ATTEMPTS_PER_HOUR: '500',
		EVERTOLD_UNSUBSCRIBE_ATTEMPTS_PER_HOUR: '500'
	};
}
```

Note for the implementer: the drill config previously set no
`EVERTOLD_UNSUBSCRIBE_ATTEMPTS_PER_HOUR`. Sharing `backendEnv` gives it one; the drill never
visits `/unsubscribe`, so this is a widening with no behavioural effect, and it is the price of
having a single copy of the rate-limit rationale.

### Step 2 — `frontend/e2e/fixtures.ts`: the worker → instance binding
**Model:** opus — this is the linchpin, and every way of getting it wrong fails *silently* by
sending a worker at another worker's backend instead of erroring.

Absolute path: `C:\Users\localuser\dev\evertold\frontend\e2e\fixtures.ts`.

Context you need without opening anything else. The file currently exports `scan(page)`,
`newScaledContext(browser)`, `expect` (re-exported from `@playwright/test`), and:

```ts
export const test = base.extend<{ fontScale: number }>({
	fontScale: [1, { option: true }],
	page: async ({ page, fontScale }, use) => {
		await applyFontScale(page, fontScale);
		await use(page);
	}
});
```

with `base` imported as `import { test as base, type Browser, type BrowserContext, type Page } from '@playwright/test';`
and private helpers `applyFontScale(target, scale)` and `projectFontScale()` further down. Leave
all of that untouched except as stated.

**Change 1 — imports.** Add nothing from `./instances`: this file must stay agnostic about
*which* table it is handed, so the drill config can hand it a different one.

**Change 2 — replace the `test` declaration** with:

```ts
export const test = base.extend<
	{ fontScale: number },
	{ instanceOrigins: string[]; instanceOrigin: string }
>({
	fontScale: [1, { option: true }],

	/**
	 * Every backend this run booted, in worker order — set by each config from `e2e/instances.ts`
	 * (`playwright.config.ts` passes all of them, `playwright.drill.config.ts` passes its single
	 * drill instance). An option rather than a direct import so the two configs can differ
	 * without this file knowing about either.
	 */
	instanceOrigins: [[], { option: true, scope: 'worker' }],

	/**
	 * This worker's own backend.
	 *
	 * Worker-scoped, not test-scoped, and keyed on `workerInfo.parallelIndex` rather than
	 * `test.info()`: `onboarding-drill.spec.ts` creates its Steward context inside
	 * `test.beforeAll`, where no test-scoped fixture exists. Playwright guarantees
	 * `0 ≤ parallelIndex < workers` and re-uses the slot when it replaces a crashed worker, so an
	 * instance — and its SQLite file — stays with the same index for the whole run.
	 */
	instanceOrigin: [
		async ({ instanceOrigins }, use, workerInfo) => {
			const origin = instanceOrigins[workerInfo.parallelIndex];
			if (!origin) {
				throw new Error(
					`worker ${workerInfo.parallelIndex} has no backend: use.instanceOrigins lists ` +
						`${instanceOrigins.length} (${instanceOrigins.join(', ') || 'none'}). ` +
						'`workers`, the `webServer` array and this list are all built from ' +
						'e2e/instances.ts — a `--workers` flag that disagrees with it is the usual cause. ' +
						'Set E2E_WORKERS instead.'
				);
			}
			await use(origin);
		},
		{ scope: 'worker' }
	],

	/**
	 * Point every context this test creates at this worker's own backend.
	 *
	 * Overriding the built-in `baseURL` option — rather than setting `use.baseURL` in the config,
	 * which is one static value for the whole run — is what makes per-worker isolation reach the
	 * places these specs actually navigate from. Playwright's `_setupArtifacts` fixture is
	 * declared `auto: 'all-hooks-included'` and copies the resolved context options into *every*
	 * context and request context created while a test or one of its hooks is running, so this
	 * one override covers all three shapes the suite uses: the `page` fixture, the many direct
	 * `browser.newContext()` calls (`newScaledContext`, `auth.spec.ts`, `email-digest.spec.ts`,
	 * `onboarding-drill.spec.ts`'s `beforeAll`, …), and the `request` fixture that
	 * `health.spec.ts`, `pwa.spec.ts`, `perf.spec.ts` and `edge-states.spec.ts` post to.
	 *
	 * It is also why every spec must import `test` from this file and not from
	 * `@playwright/test`: the base `test` has no such override. `e2e/harness.test.ts` pins that.
	 */
	baseURL: async ({ instanceOrigin }, use) => {
		await use(instanceOrigin);
	},

	page: async ({ page, fontScale }, use) => {
		await applyFontScale(page, fontScale);
		await use(page);
	}
});
```

**Change 3 — the `projectFontScale` doc comment** (currently at `fixtures.ts:73-79`) says the
helpers "are also used by specs running on the base `test`". That stops being true in Step 6.
Rewrite the last sentence to: *"Every spec now imports `test` from this file (`e2e/harness.test.ts`
pins that), but these helpers still take a bare `Browser`/`Page` and have no fixtures in scope;
`test.info()` is available to all of them and knows which project is running."*

**Invariants to preserve.** `use(page)` is called exactly once in the `page` override.
`applyFontScale`, `newScaledContext`, `projectFontScale`, `scan` and the `expect` re-export keep
their current bodies and signatures. Do not add a `baseURL` to `newScaledContext`'s
`browser.newContext()` call — the auto fixture supplies it, and passing an explicit one would
shadow the override.

### Step 3 — `frontend/playwright.config.ts`
**Model:** sonnet — a mechanical rewrite of two blocks against a named module.

Absolute path: `C:\Users\localuser\dev\evertold\frontend\playwright.config.ts`.

1. Replace the `fileURLToPath`/`path`/`here`/`origin`/`staticDir`/`dataDir` header (lines 1-14)
   with:

   ```ts
   import { defineConfig, devices } from '@playwright/test';
   import { INSTANCES, ORIGINS, WORKERS, backendCommand, backendEnv } from './e2e/instances';
   ```

   `here`, `staticDir` and `dataDir` are gone (they live in `instances.ts`); keep the
   `utcNow`/`digestWeekday` block (lines 16-25) exactly as it is, including its comment.

2. `defineConfig<{ fontScale: number }>` → `defineConfig<{ fontScale: number }, { instanceOrigins: string[] }>`.

3. Replace `workers:` (line 89) and the comment above it (lines 70-88) with:

   ```ts
   	// One backend per worker: its own port, its own EVERTOLD_DATA_DIR, its own SQLite file
   	// (see e2e/instances.ts and the `webServer` array below). Until that landed, all of them
   	// shared one uvicorn process serving the API *and* every SPA asset out of a single database,
   	// and `workers` was capped at 2 (CI: 1) because of it — at 8 workers the suite failed 19 of
   	// 193, at 4 it failed 2, at 2 it was green.
   	//
   	// It is worth keeping why those failures were so lopsided. Contention alone would merely
   	// slow a request down; what turned a slow request into a failed spec is the sync engine's
   	// backoff (src/lib/sync/engine.ts). One push timing out under load doubles the retry delay
   	// (1s → 60s), so `save-status` stays on "Saved on this device — will share when online" long
   	// past any timeout this suite could reasonably set. Raising timeouts could never have fixed
   	// that; only not overloading the server can — which is now what isolation does.
   	workers: WORKERS,
   ```

4. Leave `retries`, `expect.timeout`, `reporter`, `globalSetup`, `fullyParallel`, `testMatch`
   and the whole `projects` array untouched. **No assertion or timeout changes in this plan.**

5. Replace the `use` block (lines 112-117) with:

   ```ts
   	use: {
   		// Deliberately no `baseURL`: it is supplied per worker by e2e/fixtures.ts's `baseURL`
   		// override, from this list. Leaving the static one unset means a spec that imports `test`
   		// from '@playwright/test' by mistake fails loudly on its first relative `goto` instead of
   		// quietly sharing worker 0's backend with everybody else.
   		instanceOrigins: ORIGINS,
   		// CI only: traces are expensive to record and only ever read after an unattended
   		// failure. Locally you have the browser in front of you.
   		trace: process.env.CI ? 'retain-on-failure' : 'off'
   	},
   ```

6. Replace the whole `webServer: { … }` object (lines 155-221) with an array built from
   `INSTANCES`, keeping every existing env comment on the mail/digest/seed block verbatim:

   ```ts
   	// e2e runs against uvicorn serving the built SPA — the exact production shape the container
   	// uses — not the Vite dev server. One per worker; Playwright boots them in order before
   	// globalSetup runs, so every instance is listening by the time anything is bootstrapped.
   	webServer: INSTANCES.map((instance) => ({
   		command: backendCommand(instance.port),
   		port: instance.port,
   		reuseExistingServer: false,
   		env: {
   			...backendEnv(instance),
   			// email-digest.spec.ts's setup, all five together: mail is on, writing to the dev
   			// file mailbox rather than a real relay, and that mailbox is readable over
   			// `GET /api/dev/mailbox` (also gates `POST /api/dev/run-jobs`, which the spec calls
   			// to drive the digest sweep and email worker deterministically — never
   			// `waitForTimeout` on the real schedulers). Cadence and digest stay off so no
   			// background tick can queue or send anything the spec did not ask for.
   			EVERTOLD_MAIL_ENABLED: '1',
   			EVERTOLD_DEV_MAILBOX: '1',
   			EVERTOLD_DEV_MAILBOX_API: '1',
   			// e2e servers only: mounts POST /api/dev/bulk-entries so edge-states.spec.ts can
   			// provoke a 500-entry journal without 500 sequential writes. The production proof
   			// this route cannot exist outside e2e is test_dev_seed_api.py's 404-with-flag-off
   			// test, not this file.
   			EVERTOLD_DEV_SEED_API: '1',
   			EVERTOLD_CADENCE_ENABLED: '0',
   			EVERTOLD_DIGEST_ENABLED: '0',
   			// See `digestWeekday` above: today, 23:00, so the window's upper bound is both
   			// already past (the sweep never returns early with "not yet") and late enough to
   			// still cover an entry the spec publishes earlier the same day.
   			EVERTOLD_DIGEST_WEEKDAY: String(digestWeekday),
   			EVERTOLD_DIGEST_HOUR: '23'
   		}
   	})),
   ```

   Do **not** add a `timeout` to the `webServer` entries — the default 60s per instance is
   ample, and inventing one here would be the kind of knob-turning this work forbids.

7. Update the `globalSetup` comment (lines 109-110) to "Bootstraps a Steward on every instance
   before any spec runs; see e2e/global-setup.ts." and the `playwrightOnly` comment's
   `onboarding-drill` paragraph (lines 59-63) to say the drill needs an instance *nobody has
   bootstrapped* and that Playwright has no way to pin a spec to a `parallelIndex`, which is why
   it keeps `playwright.drill.config.ts`.

### Step 4 — `frontend/playwright.drill.config.ts`
**Model:** sonnet — same mechanical shape, one file.

Absolute path: `C:\Users\localuser\dev\evertold\frontend\playwright.drill.config.ts`.

Replace the header (lines 1-17) with:

```ts
import { defineConfig, devices } from '@playwright/test';
import { backendCommand, backendEnv, makeInstance } from './e2e/instances';

// A different port from the main suite's 8180-block so the drill can run while those servers are
// up — and, more importantly, its own database: bootstrap only ever succeeds once, and the main
// suite's globalSetup has already spent its instances'. `test-results/drill-data`, not
// `e2e-data-N`, so `just drill-onboarding`'s `rm -rf` still names the right directory.
const drill = makeInstance(0, 8174, 'drill-data');

// Exported so onboarding-drill.spec.ts can assert claim links point here without a second copy
// of the literal.
export const origin = drill.origin;
```

Then:

- `defineConfig<{ fontScale: number }>` → `defineConfig<{ fontScale: number }, { instanceOrigins: string[] }>`.
- `use:` becomes:
  ```ts
  	use: {
  		// One instance, and `workers: 1`, so parallelIndex is always 0 and e2e/fixtures.ts's
  		// `baseURL` override resolves to this drill server. Set here for the same reason the main
  		// config sets it: `fixtures.ts` must not know which config booted it.
  		instanceOrigins: [drill.origin]
  	},
  ```
  (the old `baseURL: origin` goes away — the fixture supplies it).
- `webServer` becomes:
  ```ts
  	webServer: {
  		// Unlike the main config's array this stays a single object: the drill is one sequential
  		// instance by construction. It does NOT wipe test-results/drill-data itself — that
  		// command string is `rm -rf`, a Git Bash/Unix command, and Playwright spawns
  		// webServer.command through the OS's own shell (cmd.exe on Windows), where it does not
  		// exist. The wipe lives in the justfile's `drill-onboarding` recipe, which already runs
  		// under Git Bash like every other just recipe in this repo.
  		command: backendCommand(drill.port),
  		port: drill.port,
  		reuseExistingServer: false,
  		// No mail/digest block and no EVERTOLD_DEV_SEED_API: the drill sends no mail and seeds no
  		// bulk data — Grandma writes exactly one entry, by hand, like a real elder would.
  		env: backendEnv(drill)
  	}
  ```
- Keep `testDir`, `testMatch`, `fullyParallel: false`, `workers: 1`, `expect`, `reporter`, the
  "no globalSetup, deliberately" comment and both `projects` exactly as they are. Update the
  `projects` preamble comment's reference to "playwright.config.ts's `globalSetup`" only if it
  reads false after Step 3; the reason it gives (two projects racing one bootstrap) is unchanged.

`e2e/onboarding-drill.spec.ts:6`'s `import { origin } from '../playwright.drill.config'` keeps
working — `origin` is still exported, now derived rather than literal.

### Step 5 — `frontend/e2e/global-setup.ts`
**Model:** sonnet — small, fully specified, and its failure mode is a loud throw.

Replace the whole file at `C:\Users\localuser\dev\evertold\frontend\e2e\global-setup.ts` with:

```ts
import type { FullConfig } from '@playwright/test';
import { INSTANCES, type Instance } from './instances';
import { STEWARD_NAME, STEWARD_PASSWORD } from './steward';

/**
 * Bootstrap a Steward on every instance, once, before any spec runs.
 *
 * Bootstrap can only ever succeed once per instance, and `fullyParallel` runs specs from
 * different files concurrently — so letting the specs race for it meant one won and the rest sat
 * on /setup holding a 409. `test.describe.configure({ mode: 'serial' })` cannot fix that: it
 * orders tests *within* a file, not across files.
 *
 * This stayed in global setup rather than becoming a per-worker fixture when each worker got its
 * own backend, and deliberately: bootstrap is an instance-lifecycle fact, not seeding, and doing
 * it here keeps the invariant every spec is written against — `signInAsSteward` just signs in,
 * because by the time any spec runs the Steward already exists. A per-worker fixture would have
 * to thread through `steward.ts`, `journaler.ts` and `viewer.ts`, all of which take a bare
 * `Page`, for no gain: with an instance each there is no longer a race to serialize. Playwright
 * starts every `webServer` before global setup, so all the ports below are already listening.
 *
 * A 409 is success too: it means that instance's data directory was warm. To exercise the *setup
 * screen* itself, delete `frontend/test-results/e2e-data-*` — or run `just drill-onboarding`,
 * whose config has no global setup at all because its first assertion IS the bootstrap.
 */
export default async function globalSetup(config: FullConfig): Promise<void> {
	if (config.workers !== INSTANCES.length) {
		throw new Error(
			`e2e bootstrap refused: ${config.workers} workers but ${INSTANCES.length} backends. ` +
				'Worker N talks to INSTANCES[N] (e2e/fixtures.ts), so any worker past the last ' +
				'instance would have no server to reach. `workers`, the `webServer` array and ' +
				'`use.instanceOrigins` are all built from e2e/instances.ts — override E2E_WORKERS ' +
				'rather than passing --workers.'
		);
	}

	await Promise.all(INSTANCES.map(bootstrap));
}

async function bootstrap(instance: Instance): Promise<void> {
	const response = await fetch(`${instance.origin}/api/auth/bootstrap`, {
		method: 'POST',
		headers: { 'content-type': 'application/json' },
		body: JSON.stringify({ display_name: STEWARD_NAME, password: STEWARD_PASSWORD })
	});

	if (!response.ok && response.status !== 409) {
		throw new Error(
			`e2e bootstrap failed on ${instance.origin} (worker ${instance.index}): ` +
				`${response.status} ${await response.text()}. Every spec on that worker signs in as ` +
				'this Steward, so nothing downstream can pass.'
		);
	}
}
```

### Step 6 — Move all 30 remaining specs onto the shared `test`
**Model:** haiku — fully mechanical, no judgment, and `npm run check` + `npm run lint` catch any
slip.

In `C:\Users\localuser\dev\evertold\frontend\e2e\`, rewrite the first import line of each file below
so the **runtime** bindings (`expect`, `test`) come from `'./fixtures'` and any **type** bindings
stay on `'@playwright/test'` as a separate `import type` line. Nothing else in these files
changes.

Transformation, by shape:

- `import { expect, test } from '@playwright/test';`
  → `import { expect, test } from './fixtures';`
- `import { expect, test, type Page } from '@playwright/test';`
  → `import type { Page } from '@playwright/test';` + `import { expect, test } from './fixtures';`
- the same for `type Browser`, `type Locator`, `type APIRequestContext`, combining multiple types
  into one `import type { … } from '@playwright/test';`

Files with **no** type bindings (19): `admin-guard.spec.ts`, `auth.spec.ts`,
`device-handover.spec.ts`, `device-reuse.spec.ts`, `export-import.spec.ts`, `health.spec.ts`,
`journaler-prompts.spec.ts`, `journaler-publish.spec.ts`, `journaler-trash.spec.ts`,
`journaler-write.spec.ts`, `public-private-questions.spec.ts`, `reactions.spec.ts`,
`remove-people.spec.ts`, `revoke.spec.ts`, `search-offline.spec.ts`, `shell-guard.spec.ts`,
`titles.spec.ts`, `viewer-family-loop.spec.ts`, `viewer-landing.spec.ts`.

Files with type bindings (11 — the exact set to split out): `admin-grants.spec.ts`
(`Browser`, `Page`), `audiences.spec.ts` (`Page`), `email-digest.spec.ts` (`APIRequestContext`),
`fanout.spec.ts` (`Page`), `multi-role.spec.ts` (`Page`), `offline.spec.ts` (`Browser`, `Page`),
`prompt-loop.spec.ts` (`Page`), `question-waiting.spec.ts` (`Browser`, `Page`),
`search.spec.ts` (`Locator`, `Page`), `viewer-no-leak.spec.ts` (`Page`),
`viewer-promotion.spec.ts` (`Page`).

**Do not touch** the six specs already on `./fixtures`: `a11y.spec.ts`, `edge-states.spec.ts`,
`onboarding-drill.spec.ts`, `perf.spec.ts`, `pwa.spec.ts`, `ux-rules.spec.ts`.

**Do not touch** the helper modules `steward.ts`, `journaler.ts`, `viewer.ts`, `conflict.ts`,
`elder-pages.ts`: they import `expect` (and types) from `@playwright/test`, never `test`, and
`expect` carries no `baseURL`.

Finish with `cd frontend && npm run format` and let Prettier settle import order — do not
hand-fix it (CLAUDE.md § auto-fixable lint).

### Step 7 — `frontend/e2e/harness.test.ts` (new Vitest guard)
**Model:** sonnet — small, but the import-scanning rule needs to be written precisely rather than
approximated.

Create `C:\Users\localuser\dev\evertold\frontend\e2e\harness.test.ts`, modelled on
`e2e/urls.test.ts` (same directory, `server` Vitest project, `expect.requireAssertions` is on so
every `it` must assert). Two describes:

```ts
import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { INSTANCES, ORIGINS, PORT_BASE, WORKERS } from './instances';

const here = path.dirname(fileURLToPath(import.meta.url));
```

**`describe('the e2e instance table', …)`** — four `it`s:

| name | assertion |
|---|---|
| `has one instance per worker` | `INSTANCES.length === WORKERS` and `ORIGINS.length === WORKERS` |
| `indexes instances by parallelIndex` | `INSTANCES.map((i) => i.index)` equals `[0 … WORKERS-1]` — this is the contract `fixtures.ts` looks up by |
| `gives every instance its own port and origin` | `new Set(ports).size === WORKERS`, `new Set(ORIGINS).size === WORKERS`, first port is `PORT_BASE` |
| `gives every instance its own data directory, clear of the drill's` | `new Set(dataDirs).size === WORKERS` and no `dataDir` ends with `drill-data` — sharing a database is the whole failure this work removes |

**`describe('every spec uses the shared test fixture', …)`** — one `it` per rule, over
`readdirSync(here).filter((n) => n.endsWith('.spec.ts'))`:

- `it('imports the runtime test binding only from ./fixtures')` — for every `.spec.ts`, find each
  `import … from '@playwright/test'` statement and assert none of them binds `test` as a value.
  Implement as: strip statements beginning `import type`, then for each remaining
  `@playwright/test` import, split the `{ … }` clause on commas and assert no specifier — after
  trimming — is `test`, starts with `test as `, or is a default/namespace import (`* as`).
  Report the offending file names in the assertion message, and say why: *"`test` from
  '@playwright/test' has no per-worker `baseURL` override, so that spec would drive whichever
  backend the config happens to name — silently, since a relative `goto` still resolves."*
- `it('finds specs to check')` — `expect(specs.length).toBeGreaterThan(20)`, so a broken glob
  cannot make the guard vacuously pass.

Guard `.spec.ts` only: helper modules legitimately import `expect` and types from
`@playwright/test`.

### Step 8 — Stale rationale, the smoke tier, and the CI artifact
**Model:** sonnet — small edits across five files, but each comment is a rationale that has to be
rewritten rather than deleted.

1. `C:\Users\localuser\dev\evertold\justfile`, `check-e2e-smoke` — change the recipe body to boot two
   backends instead of `WORKERS`:
   ```
   check-e2e-smoke +specs: build-web
       cd frontend && E2E_WORKERS=2 npx playwright test --project=desktop-chromium --project=mobile-iphone "$@"
   ```
   and add to the recipe's comment block: *"`E2E_WORKERS=2` because every worker now boots its own
   uvicorn (`frontend/e2e/instances.ts`) and Playwright starts them sequentially — the full
   worker count's startup would dominate a two-spec run. The full count is what `test-e2e` and
   `test-matrix` get."* Recipe **name and dependencies are unchanged**, which is all
   `backend/tests/test_ci_workflow.py` pins; the body is free.

2. `C:\Users\localuser\dev\evertold\justfile`, `test-e2e` — its comment still explains the contention
   that forced the two suites apart. Add one sentence: the split is still right (seven projects
   in one `fullyParallel` run is browser load, not just server load), but the "single
   uvicorn+SQLite server" half of the reasoning is now `frontend/e2e/instances.ts`'s job.

3. `C:\Users\localuser\dev\evertold\.github\workflows\e2e.yml` — the artifact `path:` excludes
   `!frontend/test-results/e2e-data`, which no longer matches anything. Change it to
   `!frontend/test-results/e2e-data-*` and leave `!frontend/test-results/drill-data` alone.

4. Doc comments that assert a shared instance, each to be rewritten (not deleted) to say each
   worker now has its own backend and its own SQLite file, and that unique names are still
   required because the two projects share a worker's instance across the run:
   - `frontend/e2e/steward.ts:9-12` (`signInAsSteward`) and `:59` (`uniqueName`)
   - `frontend/e2e/journaler.ts:21-22` (`signInAsNewJournaler`)
   - `frontend/e2e/viewer.ts:28-30` (`aFamily`)
   - `frontend/e2e/screens.ts` — the `setup` row's "global-setup.ts has already consumed it"
     comment becomes "…has already consumed *this instance's*".

5. `frontend/e2e/fixtures.ts:88-92` (`newScaledContext`) — its "a claim sets a session cookie, so
   each identity needs its own jar" reasoning is untouched and correct; add one line noting the
   context inherits the worker's `baseURL` from the `baseURL` override above, which is why a
   relative `goto` on these pages reaches the right backend.

## Tests

New Vitest file: `frontend/e2e/harness.test.ts` (runs under `just test-web`, `server` project).

| Test name | Setup | Expected |
|---|---|---|
| `has one instance per worker` | import `INSTANCES`, `ORIGINS`, `WORKERS` from `./instances` | both lengths equal `WORKERS` |
| `indexes instances by parallelIndex` | as above | `INSTANCES[i].index === i` for every `i` — the lookup key `fixtures.ts` uses |
| `gives every instance its own port and origin` | as above | ports and origins are each all-distinct; `INSTANCES[0].port === PORT_BASE` |
| `gives every instance its own data directory, clear of the drill's` | as above | data dirs all-distinct, none ends in `drill-data` (edge case: an instance sharing the drill's database would make the drill's own bootstrap assertion vacuous) |
| `imports the runtime test binding only from ./fixtures` | read every `e2e/*.spec.ts` | no spec binds `test` as a value from `'@playwright/test'` (edge case: `import { test as base }` and `import * as pw` must both be caught, `import type { Page }` must not) |
| `finds specs to check` | `readdirSync` over `e2e/` | more than 20 `.spec.ts` files — a broken glob must not make the guard vacuous |

No Playwright assertion, `expect.timeout` or `retries` value is added, removed or changed in this
phase.

## Verification

From the repo root, in order:

```
just check-fast
```

(`lint-api test-api lint-web test-web` — `lint-web` runs `npm run check`, which type-checks the
new fixture generics and both configs; `test-web` runs `harness.test.ts`.)

Then a narrow e2e proof that the per-worker wiring actually reaches a browser — the two commands
below stay well inside the 600s Bash ceiling, unlike `just test-e2e`, which belongs to phase 2:

```
cd frontend && npx playwright test --config playwright.drill.config.ts --project=desktop-chromium -g "a fresh instance shows the setup screen"
```

(proves the drill config's single-instance `instanceOrigins` resolves, including for the context
`onboarding-drill.spec.ts` creates in `test.beforeAll`.)

```
just check-e2e-smoke e2e/reactions.spec.ts e2e/health.spec.ts
```

(`reactions.spec.ts` is the spec that failed in the measured baseline; `health.spec.ts` exercises
the `request` fixture, which is the third shape the `baseURL` override has to reach.)

Manual smoke while the smoke tier runs: `netstat -ano | findstr :818` should show two listeners
(8180, 8181) under `E2E_WORKERS=2`, and `frontend/test-results/` should hold `e2e-data-0` and
`e2e-data-1` with separate SQLite files.

**Do not run `just test-e2e`, `just test-matrix`, `just check-full` or `just drill-onboarding`
from this phase** — CLAUDE.md § Workflow: backgrounding is denied while a plan checkpoint is in
flight and a synchronous Bash call is capped at 600s, so those get killed with no result. They
are phase 2's whole job.
