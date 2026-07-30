import { afterEach, describe, expect, it, vi } from 'vitest';
import {
	composeJournalFanout,
	composeJournalPrompt,
	getJournal,
	listJournalPrompts,
	previewJournalPrompt,
	reorderPrompt,
	retirePrompt,
	setCadence
} from '$lib/api/adminPrompts';
import { ApiError } from '$lib/api/client';

/**
 * Pins what each `adminPrompts.ts` wrapper sends and where, in the same shape as
 * `api/admin.test.ts` — this module shipped in the same phase as that convention but had no
 * test file of its own.
 *
 * `request()` itself (ApiError mapping, malformed/empty bodies, 204 handling) is already
 * covered by `api/client.test.ts`; nothing here duplicates that suite.
 */
function stubFetch(status = 200, body: unknown = {}): ReturnType<typeof vi.fn> {
	const spy = vi.fn(
		async () => new Response(status === 204 ? null : JSON.stringify(body), { status })
	);
	vi.stubGlobal('fetch', spy);
	return spy;
}

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('api/adminPrompts — each wrapper hits the right path, method, and body', () => {
	it('getJournal GETs /admin/journals/{id} with no body', async () => {
		const spy = vi.fn(async () => new Response('{}', { status: 200 }));

		await getJournal('j1', spy as unknown as typeof fetch);

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/journals/j1',
			expect.objectContaining({ method: 'GET', body: undefined })
		);
	});

	it('getJournal resolves the journal body unchanged', async () => {
		const spy = vi.fn(
			async () => new Response(JSON.stringify({ id: 'j1', cadence: 'weekly' }), { status: 200 })
		);

		await expect(getJournal('j1', spy as unknown as typeof fetch)).resolves.toMatchObject({
			id: 'j1',
			cadence: 'weekly'
		});
	});

	it('listJournalPrompts GETs /admin/journals/{id}/prompts', async () => {
		const spy = vi.fn(async () => new Response('[]', { status: 200 }));

		await listJournalPrompts('j1', spy as unknown as typeof fetch);

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/journals/j1/prompts',
			expect.objectContaining({ method: 'GET' })
		);
	});

	it('listJournalPrompts resolves an empty array unchanged', async () => {
		const spy = vi.fn(async () => new Response('[]', { status: 200 }));

		await expect(listJournalPrompts('j1', spy as unknown as typeof fetch)).resolves.toEqual([]);
	});

	it('composeJournalPrompt POSTs /admin/journals/{id}/prompts with {text}', async () => {
		const spy = stubFetch(201, { id: 'p1', text: 'What was your first job?' });

		await composeJournalPrompt('j1', 'What was your first job?');

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/journals/j1/prompts',
			expect.objectContaining({
				method: 'POST',
				body: JSON.stringify({ text: 'What was your first job?' })
			})
		);
	});

	it('composeJournalPrompt sends whatever text it is given, including blank, with no local guard', async () => {
		// Mirrors the documented client-side-validates-nothing convention (sync/prompts.test.ts's
		// "reorderPrompt accepts a negative position"): this wrapper is a thin pipe, not a
		// second copy of PromptComposeIn's server-side rule. A blank string reaches the wire and
		// the server is the one that turns it into a 422.
		const spy = stubFetch(201);

		await composeJournalPrompt('j1', '');

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/journals/j1/prompts',
			expect.objectContaining({ body: JSON.stringify({ text: '' }) })
		);
	});

	it('previewJournalPrompt POSTs /admin/journals/{id}/prompts/preview with {template_text}', async () => {
		const spy = stubFetch(200, { is_fanout: true, count: 4 });

		await previewJournalPrompt('j1', 'A memory of {each sibling}?');

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/journals/j1/prompts/preview',
			expect.objectContaining({
				method: 'POST',
				body: JSON.stringify({ template_text: 'A memory of {each sibling}?' })
			})
		);
	});

	it('composeJournalFanout POSTs /admin/journals/{id}/prompts/fanout and returns parent + prompts', async () => {
		const spy = stubFetch(201, { parent: { id: 'p0' }, prompts: [{ id: 'p1' }] });

		const composed = await composeJournalFanout('j1', 'A memory of {each sibling}?');

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/journals/j1/prompts/fanout',
			expect.objectContaining({
				method: 'POST',
				body: JSON.stringify({ template_text: 'A memory of {each sibling}?' })
			})
		);
		expect(composed.parent?.id).toBe('p0');
		expect(composed.prompts).toHaveLength(1);
	});

	it('propagates the 409 a refused admin fan-out returns', async () => {
		stubFetch(409, { detail: 'A question can ask about one group at a time.' });

		const caught = await composeJournalFanout('j1', '{each sibling} and {each child}?').catch(
			(e) => e
		);

		expect(caught).toBeInstanceOf(ApiError);
		expect((caught as ApiError).status).toBe(409);
	});

	it('reorderPrompt PATCHes /admin/prompts/{id} with {position}', async () => {
		const spy = stubFetch();

		await reorderPrompt('p1', 3);

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/prompts/p1',
			expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ position: 3 }) })
		);
	});

	it('reorderPrompt passes position 0 through unchanged (the "at min" boundary the server accepts)', async () => {
		const spy = stubFetch();

		await reorderPrompt('p1', 0);

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/prompts/p1',
			expect.objectContaining({ body: JSON.stringify({ position: 0 }) })
		);
	});

	it('reorderPrompt passes a negative position through with no client-side lower bound', async () => {
		// The server's `ge=0` rejects this as 422; the wrapper itself does not pre-validate,
		// same contract as sync/prompts.ts's reorderPrompt.
		const spy = stubFetch();

		await reorderPrompt('p1', -1);

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/prompts/p1',
			expect.objectContaining({ body: JSON.stringify({ position: -1 }) })
		);
	});

	it('retirePrompt POSTs /admin/prompts/{id}/retire with no body', async () => {
		const spy = stubFetch();

		await retirePrompt('p1');

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/prompts/p1/retire',
			expect.objectContaining({ method: 'POST', body: undefined })
		);
	});

	it('setCadence PATCHes /admin/journals/{id}/cadence with the full settings object', async () => {
		const spy = stubFetch();

		await setCadence('j1', { cadence: 'every_n_days', cadence_n: 3, timezone: 'Europe/London' });

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/journals/j1/cadence',
			expect.objectContaining({
				method: 'PATCH',
				body: JSON.stringify({ cadence: 'every_n_days', cadence_n: 3, timezone: 'Europe/London' })
			})
		);
	});

	it('setCadence passes a null cadence_n through unchanged (the "off"/"daily"/"weekly" shape)', async () => {
		const spy = stubFetch();

		await setCadence('j1', { cadence: 'daily', cadence_n: null, timezone: 'UTC' });

		expect(spy).toHaveBeenCalledWith(
			'/api/admin/journals/j1/cadence',
			expect.objectContaining({
				body: JSON.stringify({ cadence: 'daily', cadence_n: null, timezone: 'UTC' })
			})
		);
	});

	it('propagates ApiError from a failing wrapper rather than swallowing it', async () => {
		stubFetch(404, { detail: 'Not found' });

		await expect(retirePrompt('nope')).rejects.toBeInstanceOf(ApiError);
	});

	it('propagates ApiError for a 409 (reservoir prompt cannot be reordered)', async () => {
		stubFetch(409, { detail: 'Only questions you wrote can be reordered.' });

		const caught = await reorderPrompt('res-1', 0).catch((e) => e);

		expect(caught).toBeInstanceOf(ApiError);
		expect((caught as ApiError).status).toBe(409);
	});
});
