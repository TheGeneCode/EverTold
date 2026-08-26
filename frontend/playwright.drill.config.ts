import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { defineConfig, devices } from '@playwright/test';

const here = path.dirname(fileURLToPath(import.meta.url));

// A different port from playwright.config.ts's 8173 so the drill can run while the main e2e
// server is up — the two must never share a database, since bootstrap only ever succeeds once.
// Exported so onboarding-drill.spec.ts can assert claim links point here without a second copy
// of the literal.
export const origin = 'http://127.0.0.1:8174';

const staticDir = path.join(here, 'build');
// Its own directory, never e2e-data: the main suite's global-setup.ts has already spent that
// instance's one bootstrap, so a drill that touched it would find /setup already claimed and
// prove nothing about the screen it exists to test.
const dataDir = path.join(here, 'test-results', 'drill-data');

export default defineConfig<{ fontScale: number }>({
	testDir: 'e2e',
	testMatch: /onboarding-drill\.spec\.ts/,
	// The drill is a sequence (bootstrap, then create people, then claim, then write), not a
	// bag of independent specs — a parallel worker racing another for the one bootstrap is the
	// exact failure playwright.config.ts's globalSetup exists to prevent, and this config has no
	// globalSetup at all, so nothing else can prevent it here.
	fullyParallel: false,
	workers: 1,
	expect: { timeout: 15_000 },
	// `list` locally, where the terminal *is* the report. Under CI the run is unattended, so
	// add the HTML report and a trace for every failed test — that pair is the whole reason
	// the nightly workflow uploads an artifact. `open: 'never'` keeps the reporter from
	// trying to spawn a browser on a headless runner at the end of the run.
	reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
	// No globalSetup, deliberately: the drill's first assertion IS the bootstrap. A
	// pre-bootstrapped instance would make the whole spec vacuous.
	use: {
		baseURL: origin
	},
	// Both defined, but never run together: there is no `globalSetup` here (the drill's own
	// first assertion is the bootstrap), and this `webServer` — unlike playwright.config.ts's —
	// is one shared instance with no per-project isolation. Two projects racing for the same
	// one-time bootstrap is exactly the failure playwright.config.ts's `globalSetup` exists to
	// prevent, and nothing here prevents it across projects. `just drill-onboarding` therefore
	// pins `--project=desktop-chromium`; run `--project=mobile-iphone` by hand, after its own
	// `rm -rf test-results/drill-data`, for a separate WebKit pass.
	projects: [
		{ name: 'desktop-chromium', use: { ...devices['Desktop Chrome'] } },
		{ name: 'mobile-iphone', use: { ...devices['iPhone 13'] } }
	],
	webServer: {
		// Unlike playwright.config.ts, this does NOT wipe test-results/drill-data itself: that
		// command string is `rm -rf`, a Git Bash/Unix command, and Playwright spawns
		// webServer.command through the OS's own shell (cmd.exe on Windows), where it does not
		// exist. The wipe instead lives in the justfile's `drill-onboarding` recipe, which already
		// runs under Git Bash for every other just recipe in this repo.
		command:
			'uv run --project ../backend alembic -c ../backend/alembic.ini upgrade head && ' +
			'uv run --project ../backend uvicorn evertold.main:app --port 8174',
		port: 8174,
		reuseExistingServer: false,
		env: {
			EVERTOLD_STATIC_DIR: staticDir,
			EVERTOLD_DATA_DIR: dataDir,
			EVERTOLD_PUBLIC_BASE_URL: origin,
			// Same reasoning as playwright.config.ts: WebKit (mobile-iphone) does not treat
			// 127.0.0.1 as a secure context, so a Secure session cookie is silently dropped there
			// over plain http.
			EVERTOLD_COOKIE_SECURE: '0',
			// Same reasoning as playwright.config.ts: the drill signs in and claims from one shared
			// 127.0.0.1 address, and the production defaults (10/hour each) are sized for a family,
			// not repeated local runs of this drill.
			EVERTOLD_LOGIN_ATTEMPTS_PER_HOUR: '500',
			EVERTOLD_CLAIM_ATTEMPTS_PER_HOUR: '500'
			// No mail/digest block and no EVERTOLD_DEV_SEED_API: the drill sends no mail and seeds
			// no bulk data — Grandma writes exactly one entry, by hand, like a real elder would.
		}
	}
});
