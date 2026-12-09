import { describe, expect, it, vi } from 'vitest';
import {
	classifyError,
	MAX_RECORDING_MS,
	pickMimeType,
	startRecording,
	type RecorderDeps
} from '#lib/voice/recorder.ts';

class FakeRecorder extends EventTarget {
	static isTypeSupported(): boolean {
		return true;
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
		for (const size of [1, 2, 3]) {
			const chunk = new Event('dataavailable');
			Object.defineProperty(chunk, 'data', { value: new Blob(['x'.repeat(size)]) });
			this.dispatchEvent(chunk);
		}
		this.dispatchEvent(new Event('stop'));
	}
}

function setup(): { deps: RecorderDeps; tracks: { stop: ReturnType<typeof vi.fn> }[] } {
	const tracks = [{ stop: vi.fn() }, { stop: vi.fn() }];
	const stream = { getTracks: () => tracks } as unknown as MediaStream;
	return {
		tracks,
		deps: {
			getUserMedia: vi.fn(() => Promise.resolve(stream)),
			MediaRecorderCtor: FakeRecorder as unknown as typeof MediaRecorder
		}
	};
}

describe('pickMimeType', () => {
	it('prefers webm/opus, falls back to mp4, else null', () => {
		expect(pickMimeType(() => true)).toBe('audio/webm;codecs=opus');
		expect(pickMimeType((t) => t === 'audio/mp4')).toBe('audio/mp4');
		expect(pickMimeType(() => false)).toBeNull();
	});
});

describe('classifyError', () => {
	it('maps DOMException names', () => {
		expect(classifyError({ name: 'NotAllowedError' })).toBe('denied');
		expect(classifyError({ name: 'SecurityError' })).toBe('denied');
		expect(classifyError({ name: 'NotFoundError' })).toBe('no-device');
		expect(classifyError({ name: 'OverconstrainedError' })).toBe('no-device');
		expect(classifyError(new Error('boom'))).toBe('failed');
		expect(classifyError(null)).toBe('failed');
	});
});

describe('startRecording', () => {
	it('releases every track and returns all chunks, stripping mime parameters', async () => {
		const { deps, tracks } = setup();
		const recording = await startRecording(deps);
		const finished = await recording.stop();

		expect(finished.blob.size).toBe(6);
		expect(finished.mime).toBe('audio/webm');
		expect(finished.hitLimit).toBe(false);
		tracks.forEach((t) => expect(t.stop).toHaveBeenCalledTimes(1));
		// Idempotent: a second stop is the same result, not a second stop of the recorder.
		expect(await recording.stop()).toBe(finished);
	});

	it('auto-stops at MAX_RECORDING_MS with hitLimit, once', async () => {
		vi.useFakeTimers();
		try {
			const { deps } = setup();
			const recording = await startRecording({
				...deps,
				setTimeout: globalThis.setTimeout,
				clearTimeout: globalThis.clearTimeout
			});
			const cb = vi.fn();
			recording.onAutoStop(cb);
			await vi.advanceTimersByTimeAsync(MAX_RECORDING_MS);

			expect(cb).toHaveBeenCalledTimes(1);
			expect(cb.mock.calls[0][0].hitLimit).toBe(true);
		} finally {
			vi.useRealTimers();
		}
	});

	it('cancelOnUnmount returns the audio, never null after data', async () => {
		const { deps } = setup();
		const recording = await startRecording(deps);
		const result = await recording.cancelOnUnmount();

		expect(result).not.toBeNull();
		expect(result?.blob.size).toBe(6);
	});

	it('recorder error event rejects stop(), releases tracks, and cancelOnUnmount yields null', async () => {
		class ErroringRecorder extends FakeRecorder {
			override stop(): void {
				this.state = 'inactive';
				this.dispatchEvent(new Event('error'));
			}
		}
		const { deps, tracks } = setup();
		deps.MediaRecorderCtor = ErroringRecorder as unknown as typeof MediaRecorder;
		const recording = await startRecording(deps);

		await expect(recording.stop()).rejects.toThrow();
		tracks.forEach((t) => expect(t.stop).toHaveBeenCalledTimes(1));
		expect(await recording.cancelOnUnmount()).toBeNull();
	});

	it('releases the microphone when the MediaRecorder constructor throws', async () => {
		class ThrowingRecorder extends FakeRecorder {
			constructor(stream: MediaStream, options?: MediaRecorderOptions) {
				super(stream, options);
				throw new Error('bad options');
			}
		}
		const { deps, tracks } = setup();
		deps.MediaRecorderCtor = ThrowingRecorder as unknown as typeof MediaRecorder;

		await expect(startRecording(deps)).rejects.toThrow('bad options');
		tracks.forEach((t) => expect(t.stop).toHaveBeenCalledTimes(1));
	});

	it('a manual stop cancels the cap timer so auto-stop never fires', async () => {
		vi.useFakeTimers();
		try {
			const { deps } = setup();
			const recording = await startRecording({
				...deps,
				setTimeout: globalThis.setTimeout,
				clearTimeout: globalThis.clearTimeout
			});
			const cb = vi.fn();
			recording.onAutoStop(cb);
			await recording.stop();
			await vi.advanceTimersByTimeAsync(MAX_RECORDING_MS * 2);

			expect(cb).not.toHaveBeenCalled();
		} finally {
			vi.useRealTimers();
		}
	});

	it('rejects with a classifiable error when the microphone is refused', async () => {
		const { deps } = setup();
		deps.getUserMedia = vi.fn(() => Promise.reject({ name: 'NotAllowedError' }));
		await expect(startRecording(deps)).rejects.toSatisfy(
			(e: unknown) => classifyError(e) === 'denied'
		);
	});
});
