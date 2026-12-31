import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchFeatures } from '#lib/api/features.ts';
import EntryEditor from '#lib/components/EntryEditor.svelte';
import { refreshFeatures } from '#lib/features/store.svelte.ts';
import { db, toMirrorEntry } from '#lib/sync/db.ts';
import { makeAttachment, makeEntry } from '#lib/sync/test-helpers.ts';
import { pointer } from '#lib/testing/pointer.ts';

/**
 * The editor honours the Steward's voice switch without ever hiding a recording that already
 * exists or interrupting one in progress. The browser recorder is stubbed globally (the editor
 * passes no test seam); the queue, mirror and outbox are real.
 */

vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
vi.mock('#lib/api/features.ts', () => ({ fetchFeatures: vi.fn() }));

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

async function setSwitch(on: boolean): Promise<void> {
	vi.mocked(fetchFeatures).mockResolvedValue({
		voice_recording: on,
		transcription: true,
		transcriber_missing: false
	});
	await refreshFeatures();
}

beforeEach(async () => {
	vi.clearAllMocks();
	await db.entries.clear();
	await db.outbox.clear();
	await db.pendingUploads.clear();
	URL.createObjectURL = vi.fn(() => 'blob:recording');
	URL.revokeObjectURL = vi.fn();
	vi.stubGlobal('MediaRecorder', FakeMediaRecorder);
	const stream = { getTracks: () => [{ stop: vi.fn() }] };
	Object.defineProperty(navigator, 'mediaDevices', {
		configurable: true,
		value: { getUserMedia: vi.fn(() => Promise.resolve(stream)) }
	});
	await setSwitch(true);
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('the Steward voice switch in the editor', () => {
	it('hides the recorder entirely when voiceRecording is off, typing unaffected', async () => {
		await setSwitch(false);
		mount(EntryEditor, { props: { entry: null, journalId: 'journal-1' } });

		expect(screen.queryByTestId('voice-record')).toBeNull();
		expect(screen.queryByTestId('voice-unsupported')).toBeNull();
		await fireEvent.input(screen.getByTestId('entry-body'), { target: { value: 'Typed' } });
		expect(screen.getByTestId('entry-body')).toHaveValue('Typed');
	});

	it('still lists pending recordings when voiceRecording is off', async () => {
		const entry = makeEntry({ id: 'entry-1' });
		await db.pendingUploads.put({
			id: 'upload-1',
			entry_id: 'entry-1',
			person_id: null,
			blob: new Blob(['abc'], { type: 'audio/webm' }),
			mime: 'audio/webm',
			filename: 'recording-2026-12-09.webm',
			duration_ms: 3000,
			created_at: '2026-12-09T10:00:00.000Z',
			state: 'queued',
			attempts: 0,
			last_status: null
		});
		await setSwitch(false);
		mount(EntryEditor, { props: { entry, journalId: 'journal-1' } });

		expect(screen.queryByTestId('voice-record')).toBeNull();
		expect(await screen.findByTestId('pending-recording')).toBeInTheDocument();
	});

	it('does not unmount the recorder when the switch flips off mid-recording', async () => {
		mount(EntryEditor, { props: { entry: null, journalId: 'journal-1' } });
		await fireEvent.click(screen.getByTestId('voice-record'));
		await screen.findByTestId('voice-stop');

		await setSwitch(false);
		expect(screen.getByTestId('voice-stop')).toBeInTheDocument();

		await fireEvent.click(screen.getByTestId('voice-stop'));
		await vi.waitFor(async () => expect(await db.pendingUploads.count()).toBe(1));
		// Once idle again, the recorder follows the switch and goes away.
		await vi.waitFor(() => expect(screen.queryByTestId('voice-record')).toBeNull());
	});

	it('does not unmount the recorder when the switch flips off under the tap that starts it', async () => {
		mount(EntryEditor, { props: { entry: null, journalId: 'journal-1' } });
		const record = screen.getByTestId('voice-record');

		pointer('pointerdown', {}, record);
		await setSwitch(false);
		pointer('pointerup', {}, record);
		await fireEvent.click(record);
		await new Promise((done) => setTimeout(done, 50));

		expect(screen.getByTestId('voice-stop')).toBeInTheDocument();
	});

	it('Add these words goes through autosave as an ordinary edit', async () => {
		const entry = makeEntry({
			id: 'entry-1',
			body: 'Hello.',
			attachments: [
				makeAttachment({
					id: 'a1',
					kind: 'audio',
					transcript: 'We had a little house.',
					transcript_status: 'done',
					transcript_source: 'machine'
				})
			]
		});
		await db.entries.put(toMirrorEntry(entry));
		mount(EntryEditor, { props: { entry, journalId: 'journal-1' } });

		await fireEvent.click(await screen.findByTestId('audio-add-words'));
		expect(screen.getByTestId('entry-body')).toHaveValue('Hello.\n\nWe had a little house.');
		expect(await screen.findByTestId('audio-words-added')).toBeInTheDocument();
		await vi.waitFor(
			async () =>
				expect((await db.outbox.toArray()).some((op) => op.action === 'update')).toBe(true),
			{ timeout: 5000 }
		);
	});

	it('recording actions follow the connection while the editor stays open', async () => {
		const onLine = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(true);
		try {
			const entry = makeEntry({
				id: 'entry-1',
				attachments: [makeAttachment({ id: 'a1', kind: 'audio' })]
			});
			await db.entries.put(toMirrorEntry(entry));
			mount(EntryEditor, { props: { entry, journalId: 'journal-1' } });
			const remove = await screen.findByTestId('audio-remove');
			expect(remove).toBeEnabled();

			onLine.mockReturnValue(false);
			await fireEvent(window, new Event('offline'));
			expect(remove).toBeDisabled();

			onLine.mockReturnValue(true);
			await fireEvent(window, new Event('online'));
			expect(remove).toBeEnabled();
		} finally {
			onLine.mockRestore();
		}
	});

	it('creates exactly one entry when recording before any typing', async () => {
		mount(EntryEditor, { props: { entry: null, journalId: 'journal-1' } });
		await fireEvent.click(screen.getByTestId('voice-record'));
		await fireEvent.click(await screen.findByTestId('voice-stop'));

		await vi.waitFor(async () => expect(await db.pendingUploads.count()).toBe(1));
		expect(await db.entries.count()).toBe(1);
		const creates = (await db.outbox.toArray()).filter((op) => op.action === 'create');
		expect(creates).toHaveLength(1);
		const [row] = await db.pendingUploads.toArray();
		expect((await db.entries.toArray())[0].id).toBe(row.entry_id);
	});
});
