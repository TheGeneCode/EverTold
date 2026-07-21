import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createAutosave, DEFAULT_DELAY_MS } from '$lib/journaler/autosave';

/**
 * The autosave engine is the highest-risk module in the writing feature: a dropped save is a
 * lost memory. These tests drive it with fake timers so the debounce window is exercised
 * without real waiting, and use hand-controlled deferred promises to reproduce the exact
 * "a change lands while a save is in flight" race the coalescing flush exists to survive.
 */

interface Deferred<T> {
	promise: Promise<T>;
	resolve: (value: T) => void;
	reject: (reason: unknown) => void;
}

function deferred<T>(): Deferred<T> {
	let resolve!: (value: T) => void;
	let reject!: (reason: unknown) => void;
	const promise = new Promise<T>((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

beforeEach(() => {
	vi.useFakeTimers();
});

afterEach(() => {
	vi.useRealTimers();
	vi.restoreAllMocks();
});

describe('createAutosave debounce', () => {
	it('saves once after the debounce window, with the last value', async () => {
		const saveFn = vi.fn().mockResolvedValue(undefined);
		const autosave = createAutosave<string>({ saveFn });

		autosave.change('1');
		autosave.change('2');
		autosave.change('3');
		await vi.advanceTimersByTimeAsync(DEFAULT_DELAY_MS);

		expect(saveFn).toHaveBeenCalledTimes(1);
		expect(saveFn).toHaveBeenCalledWith('3');
	});

	it('does not save before the window elapses', async () => {
		const saveFn = vi.fn().mockResolvedValue(undefined);
		const autosave = createAutosave<string>({ saveFn });

		autosave.change('x');
		await vi.advanceTimersByTimeAsync(DEFAULT_DELAY_MS - 1);

		expect(saveFn).not.toHaveBeenCalled();
		expect(autosave.status()).toBe('pending');
	});
});

describe('createAutosave flush', () => {
	it('saves immediately without waiting for the timer', async () => {
		const saveFn = vi.fn().mockResolvedValue(undefined);
		const autosave = createAutosave<string>({ saveFn });

		autosave.change('now');
		await autosave.flush();

		expect(saveFn).toHaveBeenCalledTimes(1);
		expect(autosave.status()).toBe('saved');
	});

	it('is a no-op when nothing is pending', async () => {
		const saveFn = vi.fn().mockResolvedValue(undefined);
		const autosave = createAutosave<string>({ saveFn });

		await autosave.flush();

		expect(saveFn).not.toHaveBeenCalled();
		expect(autosave.status()).toBe('idle');
	});

	it('does not drop a change that lands during an in-flight save', async () => {
		const deferreds: Array<Deferred<unknown>> = [];
		const saveFn = vi.fn((_value: string) => {
			const d = deferred<unknown>();
			deferreds.push(d);
			return d.promise;
		});
		const autosave = createAutosave<string>({ saveFn });

		autosave.change('a');
		const flushed = autosave.flush(); // begins saving 'a'
		await Promise.resolve();
		expect(saveFn).toHaveBeenNthCalledWith(1, 'a');

		autosave.change('b'); // arrives while 'a' is in flight
		deferreds[0].resolve(undefined); // 'a' settles → the loop picks up 'b'
		await Promise.resolve();
		await Promise.resolve();
		expect(saveFn).toHaveBeenNthCalledWith(2, 'b');

		deferreds[1].resolve(undefined);
		await flushed;

		expect(saveFn).toHaveBeenCalledTimes(2);
		expect(autosave.status()).toBe('saved');
	});
});

describe('createAutosave failure handling', () => {
	it('leaves the value dirty after a failed save and retries it on the next flush', async () => {
		const saveFn = vi
			.fn()
			.mockRejectedValueOnce(new Error('server down'))
			.mockResolvedValue(undefined);
		const autosave = createAutosave<string>({ saveFn });

		autosave.change('x');
		await autosave.flush();

		expect(autosave.status()).toBe('failed');
		expect(saveFn).toHaveBeenNthCalledWith(1, 'x');

		await autosave.flush();

		expect(saveFn).toHaveBeenNthCalledWith(2, 'x');
		expect(autosave.status()).toBe('saved');
	});

	it('recovers on the next change, carrying the newest value', async () => {
		const saveFn = vi
			.fn()
			.mockRejectedValueOnce(new Error('server down'))
			.mockResolvedValue(undefined);
		const autosave = createAutosave<string>({ saveFn });

		autosave.change('a');
		await autosave.flush();
		expect(autosave.status()).toBe('failed');

		autosave.change('b');
		await autosave.flush();

		expect(autosave.status()).toBe('saved');
		expect(saveFn).toHaveBeenLastCalledWith('b');
	});
});

describe('createAutosave dispose', () => {
	it('cancels the pending timer so no save fires', async () => {
		const saveFn = vi.fn().mockResolvedValue(undefined);
		const autosave = createAutosave<string>({ saveFn });

		autosave.change('x');
		autosave.dispose();
		await vi.advanceTimersByTimeAsync(DEFAULT_DELAY_MS);

		expect(saveFn).not.toHaveBeenCalled();
	});
});
