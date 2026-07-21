/**
 * Debounced autosave with coalescing flush.
 *
 * UX-PRINCIPLES §11 forbids any unsaved-changes modal, which means nothing may ever depend
 * on the writer confirming anything — the engine alone is responsible for getting the last
 * keystroke to the server. Two rules make that true:
 *
 *  1. A flush that arrives while a save is in flight does not cancel or drop; it queues the
 *     newest value and runs again when the in-flight save settles. Dropping it would lose
 *     exactly the final edit someone made before navigating away.
 *  2. A failed save leaves the value dirty. It is never marked saved on a rejection, so the
 *     next change (or flush) retries it and the local mirror stays authoritative.
 *
 * `saveFn` is injected so phase 5 can replace the direct PATCH with the offline outbox
 * without the editor changing at all.
 */
export type AutosaveStatus = 'idle' | 'pending' | 'saved' | 'failed';

export interface AutosaveOptions<T> {
	/** Persists a value. Rejecting marks the save failed and keeps the value dirty. */
	saveFn: (value: T) => Promise<unknown>;
	/** Quiet period after the last change before saving. */
	delayMs?: number;
	/** Called on every status transition, so a component can render the chip. */
	onStatus?: (status: AutosaveStatus) => void;
}

export interface Autosave<T> {
	/** Record a new value and restart the debounce window. */
	change(value: T): void;
	/** Save any pending value now. Resolves once nothing is left in flight or queued. */
	flush(): Promise<void>;
	status(): AutosaveStatus;
	/** Cancel the pending timer. Does NOT flush — callers that need the value saved must
	 *  await `flush()` first. */
	dispose(): void;
}

export const DEFAULT_DELAY_MS = 1200;

export function createAutosave<T>(options: AutosaveOptions<T>): Autosave<T> {
	const { saveFn, delayMs = DEFAULT_DELAY_MS, onStatus } = options;

	let timer: ReturnType<typeof setTimeout> | null = null;
	let pending: { value: T } | null = null;
	let inFlight: Promise<void> | null = null;
	let status: AutosaveStatus = 'idle';

	function setStatus(next: AutosaveStatus): void {
		if (status === next) return;
		status = next;
		onStatus?.(next);
	}

	function clearTimer(): void {
		if (timer !== null) {
			clearTimeout(timer);
			timer = null;
		}
	}

	async function run(): Promise<void> {
		// Loop rather than recurse: changes that land mid-save are picked up on the next
		// pass, so the final value always wins and the stack stays flat.
		while (pending !== null) {
			const { value } = pending;
			pending = null;
			try {
				await saveFn(value);
				// Only clean if nothing new arrived while this was in flight.
				if (pending === null) setStatus('saved');
			} catch {
				// Keep it dirty: put the value back unless a newer one already replaced it.
				if (pending === null) pending = { value };
				setStatus('failed');
				return;
			}
		}
	}

	function start(): Promise<void> {
		if (inFlight !== null) return inFlight;
		inFlight = run().finally(() => {
			inFlight = null;
		});
		return inFlight;
	}

	return {
		change(value: T): void {
			pending = { value };
			setStatus('pending');
			clearTimer();
			timer = setTimeout(() => {
				timer = null;
				void start();
			}, delayMs);
		},

		async flush(): Promise<void> {
			clearTimer();
			// Await the in-flight save first, then run again for anything queued behind it.
			if (inFlight !== null) await inFlight;
			if (pending !== null) await start();
		},

		status: () => status,

		dispose(): void {
			clearTimer();
		}
	};
}
