import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'vitest/config';
import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';

export default defineConfig({
	plugins: [
		tailwindcss(),
		sveltekit({
			compilerOptions: {
				// Force runes mode for the project, except for libraries. Can be removed in svelte 6.
				runes: ({ filename }) =>
					filename.split(/[/\\]/).includes('node_modules') ? undefined : true
			},

			// Single-page app: everything is rendered in the browser and FastAPI serves
			// the built files, falling back to index.html for deep links (see phase 3).
			adapter: adapter({ fallback: 'index.html' })
		})
	],
	server: {
		proxy: {
			// `just dev-api` runs the backend on :8000; the SPA calls /api/* relatively
			// in dev and in production alike.
			'/api': 'http://localhost:8000'
		}
	},
	test: {
		expect: { requireAssertions: true },
		projects: [
			{
				extends: './vite.config.ts',
				test: {
					name: 'server',
					environment: 'node',
					include: ['src/**/*.{test,spec}.{js,ts}'],
					exclude: ['src/**/*.svelte.{test,spec}.{js,ts}', 'src/lib/sync/**']
				}
			},
			{
				extends: './vite.config.ts',
				test: {
					// Dexie needs a real IndexedDB. `fake-indexeddb/auto` installs an in-memory
					// one on globalThis at import time, which is why it is a setup file rather
					// than an import inside each spec.
					name: 'idb',
					environment: 'node',
					setupFiles: ['./src/lib/sync/test-setup.ts'],
					include: ['src/lib/sync/**/*.test.ts']
				}
			}
		]
	}
});
