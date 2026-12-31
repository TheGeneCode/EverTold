import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import VoiceRecorder from '#lib/components/VoiceRecorder.svelte';
import type { PendingUpload } from '#lib/sync/db.ts';
import { engine } from '#lib/sync/engine.ts';
import { queueRecording } from '#lib/sync/uploads.ts';
import { strings } from '#lib/strings.ts';
import type { RecorderDeps } from '#lib/voice/recorder.ts';

/**
 * The no-loss guarantees of the recorder component: queue before sync, keep the audio when the
 * queue refuses it, and queue it anyway when the screen goes away mid-recording. The browser
 * recorder is a fake injected through `deps`; the queue and the engine are mocked so the order
 * of the two calls is observable.
 */

vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('#lib/sync/uploads.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/sync/uploads.ts')>()),
	queueRecording: vi.fn()
}));

const ROW: PendingUpload = {
	id: 'upload-1',
	entry_id: 'entry-1',
	person_id: 'p1',
	blob: new Blob(['abc'], { type: 'audio/webm' }),
	mime: 'audio/webm',
	filename: 'recording-2026-12-09.webm',
	duration_ms: 3000,
	created_at: '2026-12-09T10:00:00.000Z',
	state: 'queued',
	attempts: 0,
	last_status: null
};

/** Emits one non-empty chunk then `stop`, as a real recorder does on `stop()`. */
class FakeMediaRecorder extends EventTarget {
	static isTypeSupported(type: string): boolean {
		return type === 'audio/webm;codecs=opus';
	}
	state: RecordingState = 'inactive';
	readonly mimeType: string;
	constructor(_stream: MediaStream, options?: MediaRecorderOptions) {
		super();
		this.mimeType = options?.mimeType ?? '';
	}
	start(): void {
		this.state = 'recording';
	}
	stop(): void {
		this.state = 'inactive';
		const chunk = new Event('dataavailable');
		Object.defineProperty(chunk, 'data', { value: new Blob(['abc'], { type: this.mimeType }) });
		this.dispatchEvent(chunk);
		this.dispatchEvent(new Event('stop'));
	}
}

function fakeDeps(getUserMedia?: RecorderDeps['getUserMedia']): RecorderDeps {
	const stream = { getTracks: () => [{ stop: vi.fn() }] } as unknown as MediaStream;
	return {
		getUserMedia: getUserMedia ?? vi.fn(() => Promise.resolve(stream)),
		MediaRecorderCtor: FakeMediaRecorder as unknown as typeof MediaRecorder
	};
}

async function recordThenStop(): Promise<void> {
	await fireEvent.click(screen.getByTestId('voice-record'));
	await fireEvent.click(await screen.findByTestId('voice-stop'));
}

let consoleError: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
	vi.clearAllMocks();
	// jsdom ships no object URLs; the download link only needs one to exist.
	URL.createObjectURL = vi.fn(() => 'blob:recording');
	URL.revokeObjectURL = vi.fn();
	consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
});

afterEach(() => {
	consoleError.mockRestore();
});

describe('VoiceRecorder', () => {
	it('says it is getting ready while the microphone starts', async () => {
		let release!: (value: MediaStream) => void;
		const held = new Promise<MediaStream>((resolve) => (release = resolve));
		const deps = fakeDeps(vi.fn(() => held));
		mount(VoiceRecorder, { props: { ensureEntry: vi.fn(), deps } });

		await fireEvent.click(screen.getByTestId('voice-record'));

		const record = screen.getByTestId('voice-record');
		expect(record).toHaveAttribute('data-busy');
		expect(record).toHaveTextContent(strings.busy.gettingReady);

		release({ getTracks: () => [] } as unknown as MediaStream);
		await screen.findByTestId('voice-stop');
	});

	it('queues before syncing', async () => {
		const order: string[] = [];
		vi.mocked(queueRecording).mockImplementation(async () => {
			order.push('queue:start');
			await new Promise((resolve) => setTimeout(resolve, 0));
			order.push('queue:done');
			return ROW;
		});
		vi.mocked(engine.syncNow).mockImplementation(() => {
			order.push('sync');
			return Promise.resolve();
		});
		const ensureEntry = vi.fn(() => Promise.resolve('entry-1'));
		const onqueued = vi.fn();
		mount(VoiceRecorder, { props: { ensureEntry, onqueued, deps: fakeDeps() } });

		await fireEvent.click(screen.getByTestId('voice-record'));
		await vi.waitFor(() =>
			expect(screen.getByTestId('voice-announcement')).toHaveTextContent(strings.voice.recording)
		);
		await fireEvent.click(screen.getByTestId('voice-stop'));

		await vi.waitFor(() => expect(engine.syncNow).toHaveBeenCalledTimes(1));
		expect(order).toEqual(['queue:start', 'queue:done', 'sync']);
		expect(ensureEntry).toHaveBeenCalledTimes(1);
		expect(vi.mocked(queueRecording).mock.calls[0][1]).toMatchObject({
			entryId: 'entry-1',
			mime: 'audio/webm'
		});
		expect(onqueued).toHaveBeenCalledWith(ROW);
		await vi.waitFor(() =>
			expect(screen.getByTestId('voice-announcement')).toHaveTextContent(
				strings.voice.savedOnDevice
			)
		);
		expect(screen.getByTestId('voice-record')).toBeInTheDocument();
	});

	it('keeps audio when queueing fails', async () => {
		vi.mocked(queueRecording).mockRejectedValueOnce(new Error('disk full'));
		mount(VoiceRecorder, {
			props: { ensureEntry: () => Promise.resolve('entry-1'), deps: fakeDeps() }
		});

		await recordThenStop();

		expect(await screen.findByTestId('voice-save-failed')).toHaveTextContent(
			strings.voice.saveFailed
		);
		const copy = screen.getByTestId('voice-save-copy');
		expect(copy).toHaveAttribute('href', 'blob:recording');
		expect(copy).toHaveAttribute('download', 'recording.webm');
		expect(screen.queryByTestId('voice-record')).toBeNull();
		expect(engine.syncNow).not.toHaveBeenCalled();

		// The held audio is the same recording a retry queues — nothing was dropped.
		const failedBlob = vi.mocked(queueRecording).mock.calls[0][1].blob;
		vi.mocked(queueRecording).mockResolvedValueOnce(ROW);
		await fireEvent.click(screen.getByTestId('voice-try-again'));
		await vi.waitFor(() => expect(engine.syncNow).toHaveBeenCalledTimes(1));
		expect(vi.mocked(queueRecording).mock.calls[1][1].blob).toBe(failedBlob);
		expect(screen.queryByTestId('voice-save-failed')).toBeNull();
	});

	it('queues the recording when the screen goes away mid-recording', async () => {
		vi.mocked(queueRecording).mockResolvedValue(ROW);
		const { unmount } = mount(VoiceRecorder, {
			props: { ensureEntry: () => Promise.resolve('entry-1'), deps: fakeDeps() }
		});

		await fireEvent.click(screen.getByTestId('voice-record'));
		await screen.findByTestId('voice-stop');
		unmount();

		await vi.waitFor(() => expect(queueRecording).toHaveBeenCalledTimes(1));
		await vi.waitFor(() => expect(engine.syncNow).toHaveBeenCalledTimes(1));
	});

	it('shows denied copy', async () => {
		const denied = vi.fn(() => Promise.reject(new DOMException('blocked', 'NotAllowedError')));
		mount(VoiceRecorder, {
			props: { ensureEntry: () => Promise.resolve('entry-1'), deps: fakeDeps(denied) }
		});

		await fireEvent.click(screen.getByTestId('voice-record'));

		expect(await screen.findByTestId('voice-error')).toHaveTextContent(strings.voice.denied);
		expect(screen.getByTestId('voice-record')).toBeEnabled();
		expect(queueRecording).not.toHaveBeenCalled();
	});

	it('hidden when unsupported', () => {
		// jsdom ships neither `MediaRecorder` nor `navigator.mediaDevices`, so empty deps fall
		// through to globals that are not there — the shape of an old browser.
		expect(typeof MediaRecorder).toBe('undefined');
		mount(VoiceRecorder, { props: { ensureEntry: () => Promise.resolve('entry-1'), deps: {} } });

		expect(screen.queryByTestId('voice-record')).toBeNull();
		expect(screen.getByTestId('voice-unsupported')).toHaveTextContent(strings.voice.unsupported);
	});
});
