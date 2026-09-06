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

export default defineConfig<{ fontScale: number }, { instanceOrigins: string[] }>({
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
		// One instance, and `workers: 1`, so parallelIndex is always 0 and e2e/fixtures.ts's
		// `baseURL` override resolves to this drill server. Set here for the same reason the main
		// config sets it: `fixtures.ts` must not know which config booted it.
		instanceOrigins: [drill.origin]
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
});
