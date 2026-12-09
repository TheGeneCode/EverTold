/**
 * A thin, framework-free wrapper over `MediaRecorder`. It owns the mime choice, the timer, the
 * 20-minute cap and releasing the microphone, so the Svelte component is only states and copy.
 *
 * Known limit: chunks accrue in memory from the first second, but nothing reaches IndexedDB until
 * the recording stops (`queueRecording`). A crash mid-recording therefore loses that one take.
 */

export const MAX_RECORDING_MS = 20 * 60 * 1000;
export const AUDIO_BITS_PER_SECOND = 64_000;
export const PREFERRED_MIME_TYPES = [
	'audio/webm;codecs=opus',
	'audio/mp4',
	'audio/webm',
	'audio/ogg;codecs=opus'
] as const;

export type RecorderError = 'unsupported' | 'denied' | 'no-device' | 'failed';

export interface FinishedRecording {
	blob: Blob;
	mime: string;
	durationMs: number;
	hitLimit: boolean;
}

export interface RecorderDeps {
	getUserMedia?: (c: MediaStreamConstraints) => Promise<MediaStream>;
	MediaRecorderCtor?: typeof MediaRecorder;
	now?: () => number;
	setTimeout?: typeof setTimeout;
	clearTimeout?: typeof clearTimeout;
}

export interface ActiveRecording {
	readonly startedAt: number;
	elapsedMs(): number;
	/** Idempotent; resolves after the final `dataavailable`. */
	stop(): Promise<FinishedRecording>;
	/** Fired once when MAX_RECORDING_MS hits. */
	onAutoStop(cb: (r: FinishedRecording) => void): void;
	/** Stops and RETURNS the audio, never discards. Null only if nothing was captured. */
	cancelOnUnmount(): Promise<FinishedRecording | null>;
}

function resolveGetUserMedia(deps: RecorderDeps): RecorderDeps['getUserMedia'] {
	if (deps.getUserMedia) return deps.getUserMedia;
	if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) return undefined;
	return (c) => navigator.mediaDevices.getUserMedia(c);
}

function resolveCtor(deps: RecorderDeps): typeof MediaRecorder | undefined {
	if (deps.MediaRecorderCtor) return deps.MediaRecorderCtor;
	return typeof MediaRecorder === 'undefined' ? undefined : MediaRecorder;
}

export function recordingSupported(deps: RecorderDeps = {}): boolean {
	return resolveGetUserMedia(deps) !== undefined && resolveCtor(deps) !== undefined;
}

export function pickMimeType(isTypeSupported: (t: string) => boolean): string | null {
	return PREFERRED_MIME_TYPES.find((t) => isTypeSupported(t)) ?? null;
}

export function classifyError(error: unknown): RecorderError {
	const name = (error as { name?: unknown } | null)?.name;
	if (name === 'NotAllowedError' || name === 'SecurityError') return 'denied';
	if (name === 'NotFoundError' || name === 'OverconstrainedError') return 'no-device';
	return 'failed';
}

export async function startRecording(deps: RecorderDeps = {}): Promise<ActiveRecording> {
	const getUserMedia = resolveGetUserMedia(deps);
	const Ctor = resolveCtor(deps);
	if (getUserMedia === undefined || Ctor === undefined) {
		throw Object.assign(new Error('Recording is not supported here.'), { name: 'Unsupported' });
	}
	const now = deps.now ?? (() => Date.now());
	const setT = deps.setTimeout ?? setTimeout;
	const clearT = deps.clearTimeout ?? clearTimeout;

	const stream = await getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
	const release = (): void => stream.getTracks().forEach((t) => t.stop());

	let recorder: MediaRecorder;
	const chosen = pickMimeType((t) => Ctor.isTypeSupported(t));
	try {
		recorder = new Ctor(stream, {
			mimeType: chosen ?? undefined,
			audioBitsPerSecond: AUDIO_BITS_PER_SECOND
		});
	} catch (error) {
		release();
		throw error;
	}

	const chunks: Blob[] = [];
	recorder.addEventListener('dataavailable', (event: Event) => {
		const data = (event as BlobEvent).data;
		if (data && data.size > 0) chunks.push(data);
	});

	const startedAt = now();
	let hitLimit = false;
	let finished: Promise<FinishedRecording> | null = null;
	let autoStopCb: ((r: FinishedRecording) => void) | null = null;
	let timer: ReturnType<typeof setTimeout> | null = null;

	function stop(): Promise<FinishedRecording> {
		if (finished !== null) return finished;
		if (timer !== null) clearT(timer);
		finished = new Promise<FinishedRecording>((resolve, reject) => {
			recorder.addEventListener('stop', () => {
				release();
				const type = recorder.mimeType || chosen || '';
				resolve({
					blob: new Blob(chunks, { type }),
					mime: type.split(';')[0],
					durationMs: Math.max(0, now() - startedAt),
					hitLimit
				});
			});
			recorder.addEventListener('error', () => {
				release();
				reject(new Error('The recorder failed.'));
			});
			if (recorder.state === 'inactive') {
				release();
				const type = recorder.mimeType || chosen || '';
				resolve({
					blob: new Blob(chunks, { type }),
					mime: type.split(';')[0],
					durationMs: Math.max(0, now() - startedAt),
					hitLimit
				});
				return;
			}
			try {
				recorder.stop();
			} catch (error) {
				release();
				reject(error);
			}
		});
		return finished;
	}

	recorder.start(1000);
	timer = setT(() => {
		hitLimit = true;
		void stop().then((r) => autoStopCb?.(r));
	}, MAX_RECORDING_MS);

	return {
		startedAt,
		elapsedMs: () => Math.max(0, now() - startedAt),
		stop,
		onAutoStop(cb) {
			autoStopCb = cb;
		},
		async cancelOnUnmount() {
			try {
				const result = await stop();
				return result.blob.size > 0 ? result : null;
			} catch {
				return null;
			}
		}
	};
}
