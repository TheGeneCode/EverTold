import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createAutosave, DEFAULT_DELAY_MS } from '#lib/journaler/autosave.ts';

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
		// The signature is declared rather than inferred from the implementation, so the argument
		// assertions below stay type-checked without an unused parameter.
		const saveFn = vi.fn<(value: string) => Promise<unknown>>(() => {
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

	it('is a no-op when nothing was ever pending', () => {
		const saveFn = vi.fn().mockResolvedValue(undefined);
		const autosave = createAutosave<string>({ saveFn });

		expect(() => autosave.dispose()).not.toThrow();
		expect(autosave.status()).toBe('idle');
	});

	it('does not stop a save already in flight, and a later change still schedules normally', async () => {
		const d = deferred<unknown>();
		const saveFn = vi.fn().mockReturnValue(d.promise);
		const autosave = createAutosave<string>({ saveFn });

		autosave.change('x');
		const flushed = autosave.flush(); // 'x' is now in flight
		await Promise.resolve();

		// dispose() only clears the debounce timer; it deliberately does not touch the in-flight
		// save (per the doc comment: "callers that need the value saved must await flush() first").
		autosave.dispose();
		d.resolve(undefined);
		await flushed;

		expect(saveFn).toHaveBeenCalledTimes(1);
		expect(autosave.status()).toBe('saved');

		// dispose() does not permanently disable the instance — a subsequent change still debounces
		// and saves normally.
		autosave.change('y');
		await vi.advanceTimersByTimeAsync(DEFAULT_DELAY_MS);
		expect(saveFn).toHaveBeenNthCalledWith(2, 'y');
	});
});

describe('createAutosave overlapping flush calls', () => {
	it('calling flush() twice back-to-back saves the pending value exactly once', async () => {
		const saveFn = vi.fn().mockResolvedValue(undefined);
		const autosave = createAutosave<string>({ saveFn });

		autosave.change('only');
		const first = autosave.flush();
		const second = autosave.flush(); // fires before the first flush's save settles
		await Promise.all([first, second]);

		expect(saveFn).toHaveBeenCalledTimes(1);
		expect(saveFn).toHaveBeenCalledWith('only');
		expect(autosave.status()).toBe('saved');
	});

	it('a flush() that starts after a save already began also waits for it to settle', async () => {
		const d = deferred<unknown>();
		const saveFn = vi.fn().mockReturnValueOnce(d.promise).mockResolvedValue(undefined);
		const autosave = createAutosave<string>({ saveFn });

		autosave.change('a');
		await vi.advanceTimersByTimeAsync(DEFAULT_DELAY_MS); // timer-driven save of 'a' begins
		expect(saveFn).toHaveBeenCalledTimes(1);

		const flushed = autosave.flush(); // nothing new pending — just awaits the in-flight save
		let resolved = false;
		void flushed.then(() => {
			resolved = true;
		});
		await Promise.resolve();
		expect(resolved).toBe(false); // still waiting on 'a'

		d.resolve(undefined);
		await flushed;
		expect(resolved).toBe(true);
		expect(saveFn).toHaveBeenCalledTimes(1);
	});
});

describe('createAutosave repeated failures', () => {
	it('stays failed across consecutive rejections and only recovers once saveFn succeeds', async () => {
		const saveFn = vi.fn().mockRejectedValue(new Error('still down'));
		const autosave = createAutosave<string>({ saveFn });

		autosave.change('x');
		await autosave.flush();
		expect(autosave.status()).toBe('failed');

		await autosave.flush();
		expect(autosave.status()).toBe('failed');
		expect(saveFn).toHaveBeenCalledTimes(2);
		// Every retry still carries the same dirty value — it was never dropped.
		expect(saveFn).toHaveBeenLastCalledWith('x');

		await autosave.flush();
		expect(autosave.status()).toBe('failed');
		expect(saveFn).toHaveBeenCalledTimes(3);
	});
});

describe('createAutosave status transitions', () => {
	it('does not emit duplicate onStatus callbacks for an unchanged status', async () => {
		const saveFn = vi.fn().mockResolvedValue(undefined);
		const onStatus = vi.fn();
		const autosave = createAutosave<string>({ saveFn, onStatus });

		autosave.change('a'); // idle -> pending
		autosave.change('b'); // still pending, resets the timer but must not re-emit
		autosave.change('c'); // still pending
		expect(onStatus).toHaveBeenCalledTimes(1);
		expect(onStatus).toHaveBeenLastCalledWith('pending');

		await vi.advanceTimersByTimeAsync(DEFAULT_DELAY_MS);
		expect(onStatus).toHaveBeenCalledTimes(2);
		expect(onStatus).toHaveBeenLastCalledWith('saved');

		// A second successful save from an already-'saved' state must not re-emit 'saved'.
		autosave.change('d');
		await vi.advanceTimersByTimeAsync(DEFAULT_DELAY_MS);
		expect(onStatus).toHaveBeenCalledTimes(4); // pending, then saved
		expect(onStatus.mock.calls.map((call) => call[0])).toEqual([
			'pending',
			'saved',
			'pending',
			'saved'
		]);
	});

	it('works with no onStatus callback supplied at all', async () => {
		const saveFn = vi.fn().mockResolvedValue(undefined);
		const autosave = createAutosave<string>({ saveFn });

		autosave.change('x');
		await expect(autosave.flush()).resolves.toBeUndefined();
		expect(autosave.status()).toBe('saved');
	});
});

describe('createAutosave delayMs boundary', () => {
	it('delayMs of 0 still defers to the next timer tick rather than saving synchronously', async () => {
		const saveFn = vi.fn().mockResolvedValue(undefined);
		const autosave = createAutosave<string>({ saveFn, delayMs: 0 });

		autosave.change('x');
		expect(saveFn).not.toHaveBeenCalled(); // setTimeout(0) is still async, not synchronous

		await vi.advanceTimersByTimeAsync(0);
		expect(saveFn).toHaveBeenCalledWith('x');
	});

	it('resets the debounce window on every change rather than saving on the first', async () => {
		const saveFn = vi.fn().mockResolvedValue(undefined);
		const autosave = createAutosave<string>({ saveFn });

		autosave.change('a');
		await vi.advanceTimersByTimeAsync(DEFAULT_DELAY_MS - 1);
		autosave.change('b'); // restarts the window just before it would have fired
		await vi.advanceTimersByTimeAsync(DEFAULT_DELAY_MS - 1);
		expect(saveFn).not.toHaveBeenCalled();

		await vi.advanceTimersByTimeAsync(1);
		expect(saveFn).toHaveBeenCalledTimes(1);
		expect(saveFn).toHaveBeenCalledWith('b');
	});
});
