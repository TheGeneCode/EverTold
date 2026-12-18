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
	timeout: 120_000,
	expect: { timeout: 15_000 },
	reporter: 'list',
	use: {
		instanceOrigins: [shots.origin],
		colorScheme: 'light',
		locale: 'en-US',
		timezoneId: 'UTC'
	},
	projects: [{ name: 'docs-screenshots', use: { ...devices['Desktop Chrome'] } }],
	webServer: {
		// Seed first (fictional demo cast; --force because the dir has no .demo-seed marker yet),
		// then the same alembic + uvicorn command every e2e backend uses.
		command:
			`uv run --project ../backend python -m evertold.demo_seed --force ` +
			`--base-url ${shots.origin} --json "${manifestPath}" && ${backendCommand(shots.port)}`,
		port: shots.port,
		reuseExistingServer: false,
		timeout: 120_000,
		env: backendEnv(shots)
	}
});
