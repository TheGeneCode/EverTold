import { describe, expect, it, vi } from 'vitest';
import { describeHealth, fetchHealth, type HealthReport } from '#lib/health.ts';
import { strings } from '#lib/strings.ts';

function report(overrides: Partial<HealthReport['database']> = {}): HealthReport {
	return {
		status: 'ok',
		version: '0.1.0',
		database: { connected: true, journal_mode: 'wal', schema_revision: null, ...overrides }
	};
}

describe('describeHealth', () => {
	it('marks wal healthy', () => {
		const view = describeHealth(report());

		expect(view.ok).toBe(true);
		expect(view.headline).toContain('0.1.0');
		expect(view.detail).toBe(strings.health.databaseOk);
	});

	it('flags non-wal journal mode', () => {
		const view = describeHealth(report({ journal_mode: 'delete' }));

		expect(view.ok).toBe(false);
		expect(view.detail).toBe(strings.health.databaseWarn);
	});

	it('flags disconnected db', () => {
		const view = describeHealth(report({ connected: false }));

		expect(view.ok).toBe(false);
	});
});

describe('describeHealth — combination and casing boundaries', () => {
	it('is not ok when status is degraded even with wal active and connected', () => {
		const view = describeHealth({ ...report(), status: 'degraded' });

		expect(view.ok).toBe(false);
		// detail tracks database health only, independent of status.
		expect(view.detail).toBe(strings.health.databaseOk);
	});

	it('keeps detail on databaseOk when status is unhealthy but database is wal+connected', () => {
		const view = describeHealth({ ...report(), status: 'error' });

		expect(view.detail).toBe(strings.health.databaseOk);
		expect(view.headline).toContain('0.1.0');
	});

	it('treats journal_mode comparison as case-sensitive ("WAL" does not match "wal")', () => {
		const view = describeHealth(report({ journal_mode: 'WAL' }));

		expect(view.ok).toBe(false);
		expect(view.detail).toBe(strings.health.databaseWarn);
	});

	it('treats journal_mode comparison as exact (whitespace-padded "wal" does not match)', () => {
		const view = describeHealth(report({ journal_mode: ' wal ' }));

		expect(view.ok).toBe(false);
	});

	it('treats status comparison as case-sensitive ("OK" does not match "ok")', () => {
		const view = describeHealth({ ...report(), status: 'OK' });

		expect(view.ok).toBe(false);
	});

	it('flags disconnected db even when journal_mode reports wal', () => {
		const view = describeHealth(report({ connected: false, journal_mode: 'wal' }));

		expect(view.ok).toBe(false);
		expect(view.detail).toBe(strings.health.databaseWarn);
	});
});

describe('describeHealth — schema revision', () => {
	it('appends the revision to the detail line when present', () => {
		const view = describeHealth(report({ schema_revision: '1312f37a0f4b' }));

		expect(view.detail).toBe(
			`${strings.health.databaseOk} ${strings.health.schemaRevision('1312f37a0f4b')}`
		);
		expect(view.ok).toBe(true);
	});

	it('omits the revision entirely when the database has not been migrated', () => {
		const view = describeHealth(report({ schema_revision: null }));

		expect(view.detail).toBe(strings.health.databaseOk);
	});

	it('appends the revision to the warning detail too', () => {
		const view = describeHealth(report({ journal_mode: 'delete', schema_revision: 'abc123' }));

		expect(view.detail).toBe(
			`${strings.health.databaseWarn} ${strings.health.schemaRevision('abc123')}`
		);
	});

	it('treats an empty-string revision as absent rather than rendering "Schema ."', () => {
		const view = describeHealth(report({ schema_revision: '' }));

		expect(view.detail).toBe(strings.health.databaseOk);
	});
});

describe('describeHealth — version boundaries', () => {
	it('renders an empty-string version without throwing', () => {
		const view = describeHealth({ ...report(), version: '' });

		expect(view.headline).toBe(strings.health.connected(''));
	});

	it('passes through unicode and markup-like characters in version unchanged', () => {
		const version = '1.0.0-β <script>alert(1)</script> 🎉';
		const view = describeHealth({ ...report(), version });

		expect(view.headline).toBe(strings.health.connected(version));
		expect(view.headline).toContain(version);
	});
});

describe('describeHealth — malformed payloads (runtime shape violates TS types)', () => {
	it('throws when database is missing entirely', () => {
		const malformed = { status: 'ok', version: '0.1.0' } as unknown as HealthReport;

		expect(() => describeHealth(malformed)).toThrow(TypeError);
	});

	it('does not throw and is not ok when journal_mode is null', () => {
		const malformed = {
			...report(),
			database: { connected: true, journal_mode: null }
		} as unknown as HealthReport;

		const view = describeHealth(malformed);

		expect(view.ok).toBe(false);
		expect(view.detail).toBe(strings.health.databaseWarn);
	});

	it('does not throw and is not ok when status is undefined', () => {
		const malformed = { ...report(), status: undefined } as unknown as HealthReport;

		const view = describeHealth(malformed);

		expect(view.ok).toBe(false);
	});

	it('does not throw when version is undefined, but headline embeds the literal "undefined"', () => {
		const malformed = { ...report(), version: undefined } as unknown as HealthReport;

		const view = describeHealth(malformed);

		expect(view.headline).toBe(strings.health.connected(undefined as unknown as string));
	});
});

describe('fetchHealth', () => {
	it('throws on non-2xx', async () => {
		const fetchFn = (async () => new Response(null, { status: 503 })) as unknown as typeof fetch;

		await expect(fetchHealth(fetchFn)).rejects.toThrow('503');
	});

	it('parses payload', async () => {
		const payload = report();
		const fetchFn = (async () =>
			new Response(JSON.stringify(payload), {
				status: 200,
				headers: { 'content-type': 'application/json' }
			})) as unknown as typeof fetch;

		await expect(fetchHealth(fetchFn)).resolves.toEqual(payload);
	});

	it('uses the global fetch by default when no fetchFn is supplied', async () => {
		const payload = report();
		const globalFetch = vi.fn(
			async () =>
				new Response(JSON.stringify(payload), {
					status: 200,
					headers: { 'content-type': 'application/json' }
				})
		);
		vi.stubGlobal('fetch', globalFetch);

		try {
			await expect(fetchHealth()).resolves.toEqual(payload);
			expect(globalFetch).toHaveBeenCalledWith('/api/health');
		} finally {
			vi.unstubAllGlobals();
		}
	});

	describe.each([
		{ status: 199, ok: false },
		{ status: 200, ok: true },
		{ status: 299, ok: true },
		{ status: 300, ok: false },
		{ status: 404, ok: false },
		{ status: 500, ok: false },
		{ status: 503, ok: false }
	])('status boundary $status', ({ status, ok }) => {
		it(ok ? 'resolves' : 'throws with the numeric status in the message', async () => {
			const fetchFn = (async () =>
				({
					ok,
					status,
					json: async () => report()
				}) as unknown as Response) as unknown as typeof fetch;

			if (ok) {
				await expect(fetchHealth(fetchFn)).resolves.toEqual(report());
			} else {
				await expect(fetchHealth(fetchFn)).rejects.toThrow(`health request failed: ${status}`);
			}
		});
	});

	it('rejects with the raw SyntaxError when the 200 body is not valid JSON (not normalized)', async () => {
		const fetchFn = (async () =>
			({
				ok: true,
				status: 200,
				json: async () => {
					throw new SyntaxError('Unexpected token in JSON');
				}
			}) as unknown as Response) as unknown as typeof fetch;

		await expect(fetchHealth(fetchFn)).rejects.toThrow(SyntaxError);
	});

	it('does not validate response shape: resolves even when required fields are missing', async () => {
		const shapeless = { status: 'ok' };
		const fetchFn = (async () =>
			({
				ok: true,
				status: 200,
				json: async () => shapeless
			}) as unknown as Response) as unknown as typeof fetch;

		const result = await fetchHealth(fetchFn);

		expect(result).toEqual(shapeless);
		// The unvalidated result then crashes describeHealth downstream.
		expect(() => describeHealth(result)).toThrow(TypeError);
	});

	it('propagates a network-level rejection unmodified', async () => {
		const networkError = new TypeError('Failed to fetch');
		const fetchFn = (async () => {
			throw networkError;
		}) as unknown as typeof fetch;

		await expect(fetchHealth(fetchFn)).rejects.toBe(networkError);
	});
});
