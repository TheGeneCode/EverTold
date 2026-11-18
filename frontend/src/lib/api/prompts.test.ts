import { afterEach, describe, expect, it, vi } from 'vitest';
import {
	composeFanout,
	drawPrompt,
	getToday,
	previewPrompt,
	type FanoutComposeResult,
	type PromptPreview
} from '#lib/api/prompts.ts';
import { ApiError } from '#lib/api/client.ts';

/**
 * Pins what each `prompts.ts` wrapper sends and where, in the same shape as
 * `api/adminPrompts.test.ts`.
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

describe('api/prompts — each wrapper hits the right path, method, and body', () => {
	it('getToday GETs /journals/{id}/prompts/today', async () => {
		const spy = stubFetch(200, null);

		await getToday('j1');

		expect(spy).toHaveBeenCalledWith(
			'/api/journals/j1/prompts/today',
			expect.objectContaining({ method: 'GET' })
		);
	});

	it('drawPrompt POSTs /journals/{id}/prompts/draw with {shuffle}', async () => {
		const spy = stubFetch();

		await drawPrompt('j1', true);

		expect(spy).toHaveBeenCalledWith(
			'/api/journals/j1/prompts/draw',
			expect.objectContaining({ method: 'POST', body: JSON.stringify({ shuffle: true }) })
		);
	});

	it('drawPrompt defaults shuffle to false', async () => {
		const spy = stubFetch();

		await drawPrompt('j1');

		expect(spy).toHaveBeenCalledWith(
			'/api/journals/j1/prompts/draw',
			expect.objectContaining({ body: JSON.stringify({ shuffle: false }) })
		);
	});

	it('previewPrompt posts the template text to /journals/{id}/prompts/preview', async () => {
		const spy = stubFetch(200, { is_fanout: true, count: 4 });

		await previewPrompt('j1', 'A memory of {each sibling}?');

		expect(spy).toHaveBeenCalledWith(
			'/api/journals/j1/prompts/preview',
			expect.objectContaining({
				method: 'POST',
				body: JSON.stringify({ template_text: 'A memory of {each sibling}?' })
			})
		);
	});

	it('previewPrompt returns the parsed preview, counts and instances included', async () => {
		const preview: PromptPreview = {
			is_fanout: true,
			relation: 'sibling',
			count: 2,
			instances: [
				{ fact_id: 'f1', fact_name: 'Ada', text: 'A memory of Ada?' },
				{ fact_id: 'f2', fact_name: 'Bram', text: 'A memory of Bram?' }
			],
			resolved: true,
			missing: [],
			rendered_text: ''
		};
		stubFetch(200, preview);

		await expect(previewPrompt('j1', 'A memory of {each sibling}?')).resolves.toEqual(preview);
	});

	it('previewPrompt sends whatever text it is given, including blank, with no local guard', async () => {
		// Same thin-pipe contract as `composeJournalPrompt`: the server's `min_length=1` is the
		// single source of that rule, not a second copy living in the client.
		const spy = stubFetch();

		await previewPrompt('j1', '');

		expect(spy).toHaveBeenCalledWith(
			'/api/journals/j1/prompts/preview',
			expect.objectContaining({ body: JSON.stringify({ template_text: '' }) })
		);
	});

	it('composeFanout POSTs the template text to /journals/{id}/prompts/fanout', async () => {
		const spy = stubFetch(201, { parent: null, prompts: [] });

		await composeFanout('j1', 'A memory of {each sibling}?');

		expect(spy).toHaveBeenCalledWith(
			'/api/journals/j1/prompts/fanout',
			expect.objectContaining({
				method: 'POST',
				body: JSON.stringify({ template_text: 'A memory of {each sibling}?' })
			})
		);
	});

	it('composeFanout returns parsed prompts alongside their parent', async () => {
		const result = {
			parent: { id: 'p0', state: 'template', rendered_text: 'A memory of {each sibling}?' },
			prompts: [
				{ id: 'p1', state: 'pile', rendered_text: 'A memory of Ada?', parent_prompt_id: 'p0' },
				{ id: 'p2', state: 'pile', rendered_text: 'A memory of Bram?', parent_prompt_id: 'p0' }
			]
		};
		stubFetch(201, result);

		const composed = (await composeFanout(
			'j1',
			'A memory of {each sibling}?'
		)) as unknown as typeof result;

		expect(composed.parent?.id).toBe('p0');
		expect(composed.prompts.map((one) => one.rendered_text)).toEqual([
			'A memory of Ada?',
			'A memory of Bram?'
		]);
	});

	it('composeFanout passes a null parent through for a template that was not a fan-out', async () => {
		const result: FanoutComposeResult = { parent: null, prompts: [] };
		stubFetch(201, result);

		await expect(composeFanout('j1', 'What was 1972 like?')).resolves.toEqual(result);
	});

	it('propagates the 409 a refused fan-out returns rather than swallowing it', async () => {
		// "We don't know about anyone in that group yet" — the composer shows the server's
		// plain-language copy, so the wrapper must not flatten the error into a null.
		stubFetch(409, { detail: "We don't know about anyone in that group yet." });

		const caught = await composeFanout('j1', 'A memory of {each sibling}?').catch((e) => e);

		expect(caught).toBeInstanceOf(ApiError);
		expect((caught as ApiError).status).toBe(409);
	});

	it('propagates the 404 a stranger gets from preview', async () => {
		stubFetch(404, { detail: "We couldn't find that journal." });

		await expect(previewPrompt('nope', 'anything')).rejects.toBeInstanceOf(ApiError);
	});
});
