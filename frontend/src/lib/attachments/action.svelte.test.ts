import { describe, expect, it, vi } from 'vitest';
import { ApiError } from '#lib/api/client.ts';
import { AttachmentAction } from '#lib/attachments/action.svelte.ts';

describe('AttachmentAction', () => {
	it('uses the server detail on a 409', async () => {
		const action = new AttachmentAction('fallback', vi.fn());

		const ok = await action.run(() => Promise.reject(new ApiError(409, 'X')));

		expect(ok).toBe(false);
		expect(action.error).toBe('X');
		expect(action.busy).toBe(false);
	});

	it('uses the fallback copy for other failures', async () => {
		const action = new AttachmentAction('fallback', vi.fn());

		const ok = await action.run(() => Promise.reject(new Error('boom')));

		expect(ok).toBe(false);
		expect(action.error).toBe('fallback');
	});

	it('calls onchanged once on success and clears a prior error', async () => {
		const onchanged = vi.fn();
		const action = new AttachmentAction('fallback', onchanged);
		action.error = 'old';

		const ok = await action.run(() => Promise.resolve());

		expect(ok).toBe(true);
		expect(onchanged).toHaveBeenCalledTimes(1);
		expect(action.error).toBe('');
	});
});

describe('AttachmentAction running', () => {
	it.each(['succeeds', 'fails'])(
		'names the action while held, then clears it (%s)',
		async (end) => {
			const action = new AttachmentAction('fallback', vi.fn());
			let release!: () => void;
			const held = new Promise<void>((resolve, reject) => {
				release = end === 'succeeds' ? () => resolve() : () => reject(new Error('boom'));
			});

			const done = action.run(() => held, 'save');
			expect(action.running).toBe('save');

			release();
			await done;
			expect(action.running).toBe('');
		}
	);
});
