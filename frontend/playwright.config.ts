import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { defineConfig, devices } from '@playwright/test';

const here = path.dirname(fileURLToPath(import.meta.url));

// One origin for the whole suite: Playwright navigates to it, and the backend builds claim
// link URLs from it. They must agree — a claim link pointing anywhere else is unopenable.
const origin = 'http://127.0.0.1:8173';

// Absolute paths so the backend resolves them the same way no matter which
// directory uvicorn is launched from.
const staticDir = path.join(here, 'build');
const dataDir = path.join(here, 'test-results', 'e2e-data');

// `run_digest_tick`'s window ends at `EVERTOLD_DIGEST_WEEKDAY`/`_HOUR` (instance timezone,
// which defaults to UTC — see `config.py`), today or the most recent match. That upper bound
// has to sit between "whenever email-digest.spec.ts publishes an entry" and "whenever it then
// calls the sweep" — both of which are today, at whatever real time the suite happens to run —
// so a fixed early hour (e.g. midnight) would put the window's end *before* an entry published
// later that same day and silently exclude it. Computed here instead of hardcoded: today's
// weekday plus the latest hour (23) covers virtually all of today, in the same UTC terms
// `window_for` uses (`Date.UTC` day: Sun=0…Sat=6 → Python's Mon=0…Sun=6).
const utcNow = new Date();
const digestWeekday = (utcNow.getUTCDay() + 6) % 7;

// The device-matrix projects run the audit specs only. Running the full ~25-spec suite on
// six profiles puts `just check` into tens of minutes, and a gate that slow gets switched
// off — which costs more accessibility than the extra coverage buys. The functional suite
// stays on desktop-chromium + mobile-iphone, which is where behaviour actually differs.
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
// `onboarding-drill.spec.ts` is excluded too, deliberately: it needs a genuinely fresh,
// never-bootstrapped instance (its own assertion IS the bootstrap), which this suite's
// `globalSetup` has already spent. Run under this config it can only fail — '/' no longer
// routes to '/setup' once a Steward exists. It has its own config, `playwright.drill.config.ts`,
// and its own `just drill-onboarding` recipe.
const playwrightOnly = /^(?!.*onboarding-drill\.spec\.ts$).*\.spec\.ts$/;

export default defineConfig<{ fontScale: number }>({
	testDir: 'e2e',
	testMatch: playwrightOnly,
	fullyParallel: true,
	// Playwright's default is `cpus / 2` — 8 on a 16-core box, all of them driving one uvicorn
	// process that serves the API *and* every SPA asset out of a single SQLite file. That is the
	// bottleneck, not the browsers: at 8 workers the suite failed 19 of 193 here, at 4 it failed
	// 2, and at 2 it is green. The cap costs far less than it looks — 8 and 4 workers both took
	// 4.8m, i.e. the extra parallelism was pure thrash, and 2 workers finishes in 7.5m.
	//
	// It is worth being precise about why the failures were so lopsided. Contention alone would
	// merely slow a test down; what turns a slow request into a failed spec is the sync engine's
	// backoff (src/lib/sync/engine.ts). One push timing out under load doubles the retry delay
	// (1s → 60s), so `save-status` stays on "Saved on this device — will share when online" long
	// past any timeout this suite could reasonably set. Raising timeouts cannot fix that; only
	// not overloading the server can.
	//
	// 2 was tuned on that 16-core box, which is headroom this workflow's runner doesn't have:
	// a private repo's `ubuntu-latest` is 2 vCPUs total, shared between both Playwright workers
	// *and* the uvicorn process they're hammering. That is the same contention above, just with
	// the ceiling lowered — every nightly run since e2e.yml went in has landed 2-3 spurious
	// `save-status`/sync-timeout failures for exactly this reason. CI gets 1 worker; local dev
	// keeps 2.
	workers: process.env.CI ? 1 : 2,
	// Belt-and-suspenders for whatever timing noise survives single-worker CI (a slow runner tick,
	// GC pause, etc.) — not a substitute for the fix above. A spec that fails twice in a row is
	// still reported as a failure.
	retries: process.env.CI ? 1 : 0,
	// Playwright's default is 5s, which is only ~3.8s of headroom over the editor's own 1.2s
	// autosave debounce (`createAutosave`, DEFAULT_DELAY_MS) before the round-trip to the
	// server even starts. One uvicorn process serves both the API and every SPA asset from a
	// single SQLite file, so under `fullyParallel` that margin is the first thing to go: the
	// failures land on `save-status` ("Saving…" never reaching "Shared ✓") and on `admin-people`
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
	// Bootstraps the Steward once, before any spec, so the parallel specs never race for the
	// one bootstrap this instance will ever accept. See e2e/global-setup.ts.
	globalSetup: './e2e/global-setup.ts',
	use: {
		baseURL: origin,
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
		// control clips its own label.
		{
			name: 'iphone-200pct',
			testMatch: auditOnly,
			use: { ...devices['iPhone 13'], fontScale: 2 }
		},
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
		{ name: 'ipad', testMatch: auditOnly, use: { ...devices['iPad (gen 7)'] } },
		// A small laptop, not a desktop: 1366×768 is still the commonest non-phone screen, and it
		// is where a viewport-height layout first runs out of room.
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
	// e2e runs against uvicorn serving the built SPA — the exact production shape the
	// container uses — not the Vite dev server.
	webServer: {
		// Migrate before serving, exactly as scripts/entrypoint.sh does in production.
		// Without this the e2e server runs on an empty database: health degrades to a null
		// schema_revision and any future entry-driven scenario would have no tables at all.
		command:
			'uv run --project ../backend alembic -c ../backend/alembic.ini upgrade head && ' +
			'uv run --project ../backend uvicorn evertold.main:app --port 8173',
		port: 8173,
		reuseExistingServer: false,
		env: {
			EVERTOLD_STATIC_DIR: staticDir,
			EVERTOLD_DATA_DIR: dataDir,
			// Without this the backend falls back to its default (localhost:8000) and every
			// claim link it mints points at a port nothing is listening on.
			EVERTOLD_PUBLIC_BASE_URL: origin,
			// The suite runs over plain http. Chromium treats 127.0.0.1 as a secure context and
			// keeps a `Secure` cookie anyway, but WebKit — which is what the mobile-iphone
			// project runs — does not, so the session cookie was silently dropped and every
			// signed-in assertion failed there for a reason that had nothing to do with the
			// product. The `Secure` attribute itself is pinned in backend/tests.
			EVERTOLD_COOKIE_SECURE: '0',
			// The rate limiter buckets by `request.client.host` (backend/src/evertold/auth/
			// ratelimit.py) — correct in production, where that is one family's real address,
			// but here both Playwright projects run from 127.0.0.1 and share one bucket. Every
			// spec that signs in adds an attempt to that shared bucket, and the production
			// default (10/hour) is sized for a family, not ~25 e2e specs across two projects
			// hitting the same address. Raised for this webServer only; the default and its
			// production behaviour are untouched and covered in backend/tests.
			EVERTOLD_LOGIN_ATTEMPTS_PER_HOUR: '500',
			// Same reasoning, different bucket: claim redemption has its own limit
			// (`claim_attempts_per_hour`, also 10/hour by default), and every journaler spec
			// claims a fresh link. Once the suite grew past ten claims per run the eleventh got
			// a 429 — which the claim page renders as its ordinary "this link has already been
			// used" copy, so the failure looked like a broken claim flow rather than a limit.
			EVERTOLD_CLAIM_ATTEMPTS_PER_HOUR: '500',
			// The third bucket with the same story (`unsubscribe_attempts_per_hour`, 30/hour by
			// default). `/unsubscribe` POSTs on mount, and it is an elder-facing screen — so every
			// audit walk in `ux-rules.spec.ts` and `a11y.spec.ts` visits it once per screen sweep,
			// on each of the seven projects, from the one shared 127.0.0.1 bucket. Past 30 the
			// endpoint returns 429, which the page renders as its ordinary "that link may be from
			// an old email" copy — so the failure looked like a broken screen rather than a limit.
			EVERTOLD_UNSUBSCRIBE_ATTEMPTS_PER_HOUR: '500',
			// email-digest.spec.ts's setup, all five together: mail is on, writing to the dev
			// file mailbox rather than a real relay, and that mailbox is readable over
			// `GET /api/dev/mailbox` (also gates `POST /api/dev/run-jobs`, which the spec calls
			// to drive the digest sweep and email worker deterministically — never
			// `waitForTimeout` on the real schedulers). Cadence and digest stay off so no
			// background tick can queue or send anything the spec did not ask for.
			EVERTOLD_MAIL_ENABLED: '1',
			EVERTOLD_DEV_MAILBOX: '1',
			EVERTOLD_DEV_MAILBOX_API: '1',
			// e2e server only: mounts POST /api/dev/bulk-entries so edge-states.spec.ts can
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
	}
});
