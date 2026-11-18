import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const pending = vi.fn<() => Promise<number>>();
vi.mock('#lib/sync/engine.ts', () => ({ engine: { pending: () => pending() } }));

const { watchForUpdates } = await import('./update');

/** Stands in for a ServiceWorker; only postMessage is ever called on one. */
class FakeWorker extends EventTarget {
	readonly messages: unknown[] = [];
	state: ServiceWorkerState = 'installing';

	postMessage(message: unknown): void {
		this.messages.push(message);
	}

	/** Drive the install lifecycle the way the browser would. */
	settle(state: ServiceWorkerState): void {
		this.state = state;
		this.dispatchEvent(new Event('statechange'));
	}
}

class FakeRegistration extends EventTarget {
	waiting: FakeWorker | null = null;
	installing: FakeWorker | null = null;
}

interface Harness {
	registration: FakeRegistration;
	visible(visible: boolean): void;
	hide(): void;
}

let harness: Harness;

function install({
	serviceWorker = true,
	controller = true
}: { serviceWorker?: boolean; controller?: boolean } = {}): void {
	const registration = new FakeRegistration();
	const doc = new EventTarget() as EventTarget & { visibilityState: DocumentVisibilityState };
	doc.visibilityState = 'visible';

	vi.stubGlobal('document', doc);
	vi.stubGlobal(
		'navigator',
		serviceWorker
			? {
					serviceWorker: {
						controller: controller ? {} : null,
						getRegistration: () => Promise.resolve(registration)
					}
				}
			: {}
	);

	harness = {
		registration,
		visible(visible) {
			doc.visibilityState = visible ? 'visible' : 'hidden';
		},
		hide() {
			doc.visibilityState = 'hidden';
			doc.dispatchEvent(new Event('visibilitychange'));
		}
	};
}

/** `getRegistration()` is awaited inside the watcher, so let its microtasks land. */
const settled = () => new Promise((resolve) => setTimeout(resolve, 0));

beforeEach(() => {
	pending.mockReset();
	pending.mockResolvedValue(0);
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('watchForUpdates', () => {
	it('does not activate while the page is still visible', async () => {
		install();
		const waiting = new FakeWorker();
		harness.registration.waiting = waiting;

		const stop = watchForUpdates();
		await settled();
		harness.visible(true);
		harness.registration.dispatchEvent(new Event('updatefound'));
		await settled();

		expect(waiting.messages).toEqual([]);
		stop();
	});

	it('does not activate while the outbox still has ops', async () => {
		install();
		pending.mockResolvedValue(2);
		const waiting = new FakeWorker();
		harness.registration.waiting = waiting;

		const stop = watchForUpdates();
		await settled();
		harness.hide();
		await settled();

		expect(waiting.messages).toEqual([]);
		stop();
	});

	it('activates when the page is hidden and everything is synced', async () => {
		install();
		const waiting = new FakeWorker();
		harness.registration.waiting = waiting;

		const stop = watchForUpdates();
		await settled();
		harness.hide();
		await settled();

		expect(waiting.messages).toEqual(['evertold:activate-update']);
		stop();
	});

	it('activates only once even if visibility flaps', async () => {
		install();
		const waiting = new FakeWorker();
		harness.registration.waiting = waiting;

		const stop = watchForUpdates();
		await settled();
		harness.hide();
		harness.hide();
		await settled();
		harness.hide();
		await settled();

		expect(waiting.messages).toEqual(['evertold:activate-update']);
		stop();
	});

	it('picks up a worker that finishes installing while the page is open', async () => {
		install();
		const stop = watchForUpdates();
		await settled();

		const installing = new FakeWorker();
		harness.registration.installing = installing;
		harness.registration.dispatchEvent(new Event('updatefound'));
		installing.settle('installed');
		await settled();

		// Still visible, so nothing yet — the point is that it was noticed.
		expect(installing.messages).toEqual([]);

		harness.hide();
		await settled();
		expect(installing.messages).toEqual(['evertold:activate-update']);
		stop();
	});

	it('ignores the very first install, which has no page to interrupt', async () => {
		install({ controller: false });
		const stop = watchForUpdates();
		await settled();

		const installing = new FakeWorker();
		harness.registration.installing = installing;
		harness.registration.dispatchEvent(new Event('updatefound'));
		installing.settle('installed');
		await settled();

		harness.hide();
		await settled();

		expect(installing.messages).toEqual([]);
		stop();
	});

	it('activates a worker that was already waiting when the page loaded hidden', async () => {
		install();
		const waiting = new FakeWorker();
		harness.registration.waiting = waiting;

		const stop = watchForUpdates();
		harness.visible(false);
		await settled();

		expect(waiting.messages).toEqual(['evertold:activate-update']);
		stop();
	});

	it('is a no-op without service worker support', () => {
		install({ serviceWorker: false });

		const stop = watchForUpdates();

		expect(() => stop()).not.toThrow();
	});

	it('stops listening once disposed', async () => {
		install();
		const waiting = new FakeWorker();
		harness.registration.waiting = waiting;

		const stop = watchForUpdates();
		await settled();
		stop();
		harness.hide();
		await settled();

		expect(waiting.messages).toEqual([]);
	});
});
