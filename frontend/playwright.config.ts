import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { defineConfig, devices } from '@playwright/test';

const here = path.dirname(fileURLToPath(import.meta.url));

// Absolute paths so the backend resolves them the same way no matter which
// directory uvicorn is launched from.
const staticDir = path.join(here, 'build');
const dataDir = path.join(here, 'test-results', 'e2e-data');

export default defineConfig({
	testDir: 'e2e',
	fullyParallel: true,
	reporter: 'list',
	use: {
		baseURL: 'http://127.0.0.1:8173'
	},
	projects: [
		{ name: 'desktop-chromium', use: { ...devices['Desktop Chrome'] } },
		{ name: 'mobile-iphone', use: { ...devices['iPhone 13'] } }
	],
	// e2e runs against uvicorn serving the built SPA — the exact production shape the
	// container uses — not the Vite dev server.
	webServer: {
		command: 'uv run --project ../backend uvicorn evertold.main:app --port 8173',
		port: 8173,
		reuseExistingServer: false,
		env: {
			EVERTOLD_STATIC_DIR: staticDir,
			EVERTOLD_DATA_DIR: dataDir
		}
	}
});
