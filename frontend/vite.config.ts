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
			adapter: adapter({ fallback: 'index.html' }),

			// SvelteKit owns script-src/style-src because only the build knows the hashes of
			// its own inline bootstrap. `mode: 'hash'` is required for adapter-static — there
			// is no server to mint a nonce. The backend header carries frame-ancestors and
			// HSTS, which a <meta> policy cannot express; the two must stay disjoint, because
			// browsers enforce multiple policies as an intersection.
			// See backend/src/evertold/middleware/security_headers.py.
			csp: {
				mode: 'hash',
				directives: {
					'default-src': ['self'],
					'script-src': ['self'],
					// Svelte's runtime sets inline `style` attributes for transitions and the XL
					// type toggle, which no hash can cover. Accepted deviation from a strict
					// policy: style injection is a far weaker vector than script injection, and
					// script-src stays strict.
					'style-src': ['self', 'unsafe-inline'],
					// data: for the inlined PWA icons; blob: for the QR PNG the admin screen
					// renders from an API response.
					'img-src': ['self', 'data:', 'blob:'],
					// Attachment audio is served same-origin from /api/attachments/…/blob. Stated
					// explicitly rather than inherited from default-src, so a later change to
					// default-src cannot quietly widen or break media playback.
					'media-src': ['self'],
					'font-src': ['self'],
					'connect-src': ['self'],
					'worker-src': ['self'],
					'manifest-src': ['self']
				}
			}
		})
	],
	server: {
		proxy: {
			// `just dev-api` runs the backend on :8000; the SPA calls /api/* relatively
			// in dev and in production alike.
			//
			// The object form keeps the browser's `Host`; the string form rewrites it. A phone on
			// `just dev-web-lan` (plain http) sends no `Sec-Fetch-Site`, so the write guard compares
			// `Origin` with `Host`, and a rewritten one gets every save refused.
			'/api': { target: 'http://localhost:8000' }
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
					// `e2e/*.test.ts` (not `.spec.ts`, which is Playwright's own suffix in that
					// directory) is for pure-function unit tests of e2e helpers themselves — e.g.
					// screens.ts's SCREENS/ELDER_SCREENS data invariants. Top-level only: e2e/ has
					// no subdirectories, so nothing else can collide with the pattern.
					include: ['src/**/*.{test,spec}.{js,ts}', 'e2e/*.test.ts'],
					exclude: [
						'src/**/*.svelte.{test,spec}.{js,ts}',
						'src/lib/sync/**',
						'src/lib/viewer/readState.test.ts',
						'src/lib/boot/**'
					]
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
					// `viewer/readState` stores its watermark in the mirror's `meta` table, so its
					// spec needs the same IndexedDB the sync specs do. Named file rather than the
					// whole `viewer/` directory: everything else there is pure and belongs in the
					// faster `server` project.
					//
					// `boot/identity.test.ts` calls `identity()`/`refreshIdentity()` against the
					// real `#lib/sync/db.ts` (its network-down fallback only means something against
					// a real mirror), and `db.ts` opens IndexedDB at module import time — so it
					// needs this project's `fake-indexeddb/auto` setup, not `server`'s bare node
					// environment.
					include: [
						'src/lib/sync/**/*.test.ts',
						'src/lib/viewer/readState.test.ts',
						'src/lib/boot/**/*.test.ts'
					]
				}
			},
			{
				extends: './vite.config.ts',
				// Vitest loads specs through Vite's SSR pipeline, which would hand back Svelte's
				// server build — and `mount()` does not exist there. Pinning the `browser`
				// condition is what makes a component actually mount into jsdom.
				resolve: { conditions: ['browser'] },
				test: {
					// Anything that mounts a component or touches the DOM. The `.svelte.test.ts`
					// suffix is what routes a file here — `server` excludes exactly that pattern,
					// so a spec belongs to one project or the other, never both.
					// jsdom rather than a real browser: these are unit tests of rendering logic,
					// and the real-device story belongs to Playwright (`e2e/`).
					name: 'client',
					environment: 'jsdom',
					// Node 25+ ships its own `localStorage` global, which is undefined without
					// `--localstorage-file` and shadows jsdom's. Turn it off so jsdom's is used.
					execArgv: ['--no-experimental-webstorage'],
					setupFiles: ['./src/lib/components/test-setup.ts'],
					include: ['src/**/*.svelte.{test,spec}.{js,ts}'],
					exclude: ['src/lib/sync/**']
				}
			}
		]
	}
});
