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
/** First-run setup code every e2e backend is started with (`EVERTOLD_SETUP_CODE`). */
export const E2E_SETUP_CODE = 'E2E-SETUP-CODE';

/** Worker-API Bearer token every e2e backend is started with (`EVERTOLD_TRANSCRIBER_TOKEN`, ≥ 32 chars). */
export const E2E_TRANSCRIBER_TOKEN = 'e2e-transcriber-token-0123456789abcdef';

export function backendEnv(instance: Instance): Record<string, string> {
	return {
		EVERTOLD_STATIC_DIR: STATIC_DIR,
		EVERTOLD_DATA_DIR: instance.dataDir,
		EVERTOLD_SETUP_CODE: E2E_SETUP_CODE,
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
		// Turns the worker API on so a spec can play the transcriber with `request.post`
		// (`voice-recording.spec.ts`). No real worker runs in e2e; nothing transcribes on its own.
		EVERTOLD_TRANSCRIBER_TOKEN: E2E_TRANSCRIBER_TOKEN,
		// The rate limiter buckets by `request.client.host` (backend/src/evertold/auth/
		// ratelimit.py) — correct in production, where that is one family's real address, but
		// here every worker runs from 127.0.0.1. One bucket per instance now rather than one for
		// the whole run, but the production defaults (10/hour login and claim, 30/hour
		// unsubscribe) are still sized for a family, not for a suite that signs in, claims and
		// visits /unsubscribe dozens of times. Raised for these servers only; the defaults and
		// their production behaviour are untouched and covered in backend/tests.
		EVERTOLD_LOGIN_ATTEMPTS_PER_HOUR: '500',
		EVERTOLD_LOGIN_FAILURES_PER_ACCOUNT_PER_HOUR: '500',
		EVERTOLD_CLAIM_ATTEMPTS_PER_HOUR: '500',
		EVERTOLD_UNSUBSCRIBE_ATTEMPTS_PER_HOUR: '500'
	};
}
