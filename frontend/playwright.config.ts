import { defineConfig, devices } from '@playwright/test';
import { INSTANCES, ORIGINS, WORKERS, backendCommand, backendEnv } from './e2e/instances';

// `run_digest_tick`'s window is the seven days ending at `EVERTOLD_DIGEST_WEEKDAY`/`_HOUR`
// (instance timezone, UTC by default — see `config.py`), this week's or the most recent match
// before the `now` it is given. email-digest.spec.ts publishes an entry at whatever real time
// the suite runs, then sweeps with `now` = this moment, so the moment must be *after* every
// publish of the run. Anchoring it to "today, 23:00" (the previous scheme) silently dropped
// any entry published 23:00–24:00 UTC and failed the spec deterministically for that hour.
//
// Instead: UTC midnight two days out. The window is then [5 days ago, 2 days ahead), which
// covers the whole run even when it crosses UTC midnight. The moment is fixed once in the
// runner process: Playwright workers inherit the runner's `process.env`, and `??=` stops a
// worker that re-evaluates this file (including one restarted after a failure, possibly on
// the next day) from computing a different one. The spec reads it back as its sweep `now`.
const utcNow = new Date();
process.env.EVERTOLD_E2E_DIGEST_AT ??= new Date(
	Date.UTC(utcNow.getUTCFullYear(), utcNow.getUTCMonth(), utcNow.getUTCDate() + 2)
).toISOString();
// `Date.UTC` day Sun=0…Sat=6 → Python's Mon=0…Sun=6, the convention `window_for` uses.
const digestWeekday = (new Date(process.env.EVERTOLD_E2E_DIGEST_AT).getUTCDay() + 6) % 7;

// The device-matrix projects run the audit specs only. Running the full ~35-spec suite on
// all seven projects puts `just check` into tens of minutes, and a gate that slow gets
// switched off — which costs more accessibility than the extra coverage buys. The functional
// suite stays on desktop-chromium + mobile-iphone, which is where behaviour actually differs.
//
// Even narrowed to three specs this set is not small: 39 tests per profile, so the seven
// projects together execute ux-rules + a11y + perf 39 x 7 = 273 times, against 106 x 2 = 212
// executions for the functional specs. (Those numbers reconcile with the 290 `test-e2e`
// reports: 212 functional + the 78 audit tests the two functional projects also run.) So
// *where* each project runs is a decision in its own right, recorded here rather than
// re-derived — T5 in docs/TEST-PERFORMANCE.md has the evidence behind it:
//
//   desktop-chromium, mobile-iphone     full testMatch. `just check-e2e-smoke` per change,
//                                       `just test-e2e` in `check-full` and nightly.
//   iphone-200pct, android-pixel-200pct `just test-matrix-fast` — `check-full` locally AND
//                                       the nightly matrix. The only two profiles with a
//                                       finding on record (docs/UX-AUDIT.md findings 2 and 4,
//                                       both reproducible only at 200% scale).
//   android-pixel, ipad, laptop-small   `just test-matrix` only: e2e.yml's nightly
//                                       `device-matrix` leg, plus a by-hand local run when
//                                       layout work warrants it. No local tier reaches them.
//
// Nothing here is skipped, only relocated: all seven projects still run every night at full
// strength. `backend/tests/test_ci_workflow.py` is what keeps that true.
const auditOnly = /(ux-rules|a11y|perf)\.spec\.ts/;

// GitHub Actions' `ubuntu-24.04` runner has no GPU device. `--disable-gpu` alone does not
// stop Chromium from spawning a GPU process — it only disables *accelerated rendering* — and
// on `chrome-headless-shell` (Playwright's default headless binary, the older "headless shell"
// mode) that GPU process still probes for hardware video acceleration on startup and segfaults
// (`SIGSEGV`, `cr2` a near-null offset, in the gpu-process's own racy sandbox init: "InitializeSandbox()
// called with multiple threads in process gpu-process", right after logging "drmGetDevices2() has
// not found any devices") — intermittently, once every few dozen tests, and deterministically on
// retry once it starts. With `workers: 1` in CI every Chromium project shares one browser process
// for its whole run, so that crash takes the browser down mid-suite: whichever test is mid-
// `browser.newContext()` (or mid-`browserContext.close()`) at that moment fails for a reason that
// has nothing to do with what it asserts. `channel: 'chromium'` switches to the real Chrome binary's
// "new headless mode" — the actively-maintained path Chromium itself recommends over the shell —
// which does not carry this bug; `--disable-gpu` is kept alongside it as defense in depth against
// the original vaapi probe, but is not by itself sufficient. WebKit (`mobile-iphone`, `iphone-200pct`,
// `ipad`) never launches a GPU process this way and is unaffected. No extra `playwright install`
// step needed — `npx playwright install chromium` already downloads both binaries.
const chromiumUse = { channel: 'chromium' as const, launchOptions: { args: ['--disable-gpu'] } };

// Playwright's default testMatch is `**/*.@(spec|test).?(c|m)[jt]s?(x)` — it claims `.test.ts`
// as well as `.spec.ts`. But `e2e/*.test.ts` is deliberately Vitest's (see vite.config.ts's
// `server` project: pure-function unit tests of the e2e helpers themselves, e.g. screens.ts's
// data invariants). Left on the default, Playwright loads `screens.test.ts`, hits its
// `import { describe } from 'vitest'`, and dies at collection time with `Cannot read properties
// of undefined (reading 'config')` — which aborts the whole run before a single spec executes.
// Pinning the suffix is what keeps the two runners' claims on this directory disjoint.
//
// `onboarding-drill.spec.ts` is excluded too, deliberately: it needs an instance nobody has
// bootstrapped, and Playwright has no way to pin a spec to a `parallelIndex` — every instance
// here is spent the moment `globalSetup` runs. It has its own config,
// `playwright.drill.config.ts`, and its own `just drill-onboarding` recipe.
const playwrightOnly = /^(?!.*onboarding-drill\.spec\.ts$).*\.spec\.ts$/;

export default defineConfig<{ fontScale: number }, { instanceOrigins: string[] }>({
	testDir: 'e2e',
	testMatch: playwrightOnly,
	fullyParallel: true,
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
	// Belt-and-suspenders for whatever timing noise survives single-worker CI (a slow runner tick,
	// GC pause, etc.) — not a substitute for the fix above. A spec that fails twice in a row is
	// still reported as a failure.
	retries: process.env.CI ? 1 : 0,
	// Playwright's default is 5s, which is only ~3.8s of headroom over the editor's own 1.2s
	// autosave debounce (`createAutosave`, DEFAULT_DELAY_MS) before the round-trip to the
	// server even starts. One uvicorn process serves both the API and every SPA asset from a
	// single SQLite file, so under `fullyParallel` that margin is the first thing to go: the
	// failures land on `save-status` ("Saving…" never reaching "Safe ✓") and on `admin-people`
	// (the people list still "Loading…"), always inside a shared helper, so a whole spec dies at
	// setup for a reason that has nothing to do with what it asserts. Raising the ceiling costs
	// nothing when the suite is green — a satisfied assertion returns the moment it is true —
	// and only a genuine failure now takes longer to report.
	expect: { timeout: 15_000 },
	// `list` locally, where the terminal *is* the report. Under CI the run is unattended, so
	// add the HTML report and a trace for every failed test — that pair is the whole reason
	// the nightly workflow uploads an artifact. `open: 'never'` keeps the reporter from
	// trying to spawn a browser on a headless runner at the end of the run.
	reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
	// Bootstraps a Steward on every instance before any spec runs; see e2e/global-setup.ts.
	globalSetup: './e2e/global-setup.ts',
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
	projects: [
		{
			name: 'desktop-chromium',
			use: { ...devices['Desktop Chrome'], ...chromiumUse }
		},
		{ name: 'mobile-iphone', use: { ...devices['iPhone 13'] } },
		// UX-PRINCIPLES §1: "respect OS/system font scaling — never lock font size." 200% is the
		// top of the Android and iOS accessibility sliders, and the scale at which a fixed-height
		// control clips its own label. These two are the earners of the whole matrix — they are
		// what found the blocker where the bottom bar's wrapping flex row pushed "My Journal" off
		// a 320px viewport (docs/UX-AUDIT.md finding 2) — so they are the pair `test-matrix-fast`
		// keeps in `just check-full`. WebKit and Chromium one each on purpose: perf.spec.ts and
		// a11y.spec.ts's focus-ring walk both skip on WebKit, so dropping android-pixel-200pct
		// would take those out of the local pass entirely.
		{
			name: 'iphone-200pct',
			testMatch: auditOnly,
			use: { ...devices['iPhone 13'], fontScale: 2 }
		},
		// Nightly-only (`just test-matrix`). The mid-range-Android viewport perf.spec.ts's bounds
		// were written against — but that spec applies its 4× CPU / Fast-3G throttle in-spec via
		// CDP and already runs on desktop-chromium in `test-e2e`, so what this project adds over
		// that is viewport and UA, not the slow-device simulation. No finding on record.
		{
			name: 'android-pixel',
			testMatch: auditOnly,
			use: { ...devices['Pixel 7'], ...chromiumUse }
		},
		{
			name: 'android-pixel-200pct',
			testMatch: auditOnly,
			use: { ...devices['Pixel 7'], fontScale: 2, ...chromiumUse }
		},
		// Nightly-only (`just test-matrix`). Audited 8/13/26: "PASS — no problems apparent".
		{ name: 'ipad', testMatch: auditOnly, use: { ...devices['iPad (gen 7)'] } },
		// A small laptop, not a desktop: 1366×768 is still the commonest non-phone screen, and it
		// is where a viewport-height layout first runs out of room. Nightly-only
		// (`just test-matrix`), and the weakest of the five on evidence: 37/37 green at its audit
		// on 8/14/26 with no reflow, no clipped bar and no axe violations, and its viewport is the
		// nearest of the matrix to desktop-chromium, which the functional suite runs anyway. Kept
		// rather than deleted because "has not failed yet" is a reason to stop paying for it every
		// pre-push, not a reason to stop checking it at all.
		{
			name: 'laptop-small',
			testMatch: auditOnly,
			use: {
				...devices['Desktop Chrome'],
				viewport: { width: 1366, height: 768 },
				...chromiumUse
			}
		}
	],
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
			// See `EVERTOLD_E2E_DIGEST_AT` above: the digest moment is that instant, so the
			// spec's sweep (run with `now` = the same instant) is never "not yet", and its
			// window covers every entry published during the run.
			EVERTOLD_DIGEST_WEEKDAY: String(digestWeekday),
			EVERTOLD_DIGEST_HOUR: '0'
		}
	}))
});
