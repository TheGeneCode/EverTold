import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { retryTranscription, setTranscript, trashAttachment } from '#lib/api/attachments.ts';
import { ApiError } from '#lib/api/client.ts';
import { fetchFeatures } from '#lib/api/features.ts';
import AudioAttachment from '#lib/components/AudioAttachment.svelte';
import EntryArticle from '#lib/components/EntryArticle.svelte';
import { refreshFeatures } from '#lib/features/store.svelte.ts';
import { strings } from '#lib/strings.ts';
import { makeAttachment, makeEntry } from '#lib/sync/test-helpers.ts';
import { toMirrorEntry } from '#lib/sync/db.ts';

vi.mock('#lib/api/features.ts', () => ({ fetchFeatures: vi.fn() }));
vi.mock('#lib/api/attachments.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/api/attachments.ts')>()),
	retryTranscription: vi.fn(),
	setTranscript: vi.fn(),
	trashAttachment: vi.fn()
}));

async function setFeatures(voice: boolean, transcription: boolean, missing = false): Promise<void> {
	vi.mocked(fetchFeatures).mockResolvedValue({
		voice_recording: voice,
		transcription,
		transcriber_missing: missing
	});
	await refreshFeatures();
}

const audio = (over = {}) =>
	makeAttachment({ id: 'a1', kind: 'audio', duration_ms: 61_000, ...over });
const done = (transcript: string) => audio({ transcript, transcript_status: 'done' });
const actions = (over = {}) => ({ online: true, onchanged: vi.fn(), ...over });

beforeEach(async () => {
	vi.clearAllMocks();
	await setFeatures(true, true);
});

describe('AudioAttachment', () => {
	it('renders the player with the blob URL and a duration', () => {
		mount(AudioAttachment, { props: { attachment: audio() } });
		expect(screen.getByTestId('audio-player')).toHaveAttribute('src', '/api/attachments/a1/blob');
		expect(screen.getByTestId('audio-player')).toHaveAttribute('preload', 'none');
		expect(screen.getByTestId('audio-attachment')).toHaveTextContent('1:01');
	});

	it('renders words as text, not HTML', () => {
		const { container } = mount(AudioAttachment, { props: { attachment: done('<b>x</b>') } });
		expect(screen.getByTestId('audio-words')).toHaveTextContent('<b>x</b>');
		expect(container.querySelector('b')).toBeNull();
	});

	it('shows no action buttons to a Viewer', () => {
		mount(AudioAttachment, { props: { attachment: done('Hello there') } });
		expect(screen.queryAllByRole('button')).toHaveLength(0);
	});

	it('Viewer still sees player and words with both switches off', async () => {
		await setFeatures(false, false);
		mount(AudioAttachment, { props: { attachment: done('Hello there') } });
		expect(screen.getByTestId('audio-player')).toBeInTheDocument();
		expect(screen.getByTestId('audio-words')).toHaveTextContent('Hello there');
	});

	it('hides Try again and the working line when transcription is off', async () => {
		await setFeatures(true, false);
		mount(AudioAttachment, {
			props: { attachment: audio({ transcript_status: 'pending' }), actions: actions() }
		});
		expect(screen.queryByTestId('audio-working')).toBeNull();
		expect(screen.queryByTestId('audio-retry')).toBeNull();
		expect(screen.getByTestId('audio-player')).toBeInTheDocument();
		expect(screen.getByTestId('audio-remove')).toBeInTheDocument();
	});

	it('promises the words later, not soon, when no Transcriber is around', async () => {
		const pending = { attachment: audio({ transcript_status: 'pending' }) };
		const { unmount } = mount(AudioAttachment, { props: pending });
		expect(screen.getByTestId('audio-working')).toHaveTextContent(strings.voice.wordsComing);
		unmount();

		await setFeatures(true, true, true);
		mount(AudioAttachment, { props: pending });
		expect(screen.getByTestId('audio-waiting')).toHaveTextContent(strings.voice.wordsLater);
		expect(screen.queryByTestId('audio-working')).toBeNull();
	});

	it('offers Add words, then the quiet note once the words are in the body', async () => {
		const oninsert = vi.fn();
		const { unmount } = mount(AudioAttachment, {
			props: { attachment: done('Hello there'), actions: actions({ bodyText: 'Other.', oninsert }) }
		});
		await fireEvent.click(screen.getByTestId('audio-add-words'));
		expect(oninsert).toHaveBeenCalledWith('Hello there');
		unmount();

		mount(AudioAttachment, {
			props: {
				attachment: done('Hello there'),
				actions: actions({ bodyText: 'hello, THERE.', oninsert })
			}
		});
		expect(screen.queryByTestId('audio-add-words')).toBeNull();
		expect(screen.getByTestId('audio-words-added')).toHaveTextContent(strings.voice.wordsAdded);
	});

	it('disables Fix the words offline and says why', () => {
		mount(AudioAttachment, {
			props: { attachment: done('Hello'), actions: actions({ online: false }) }
		});
		expect(screen.getByTestId('audio-fix-words')).toBeDisabled();
		expect(screen.getByTestId('audio-needs-connection')).toHaveTextContent(
			strings.voice.needsConnection
		);
	});

	it('shows the server detail when Try again is refused with 409', async () => {
		vi.mocked(retryTranscription).mockRejectedValue(new ApiError(409, 'Already being written.'));
		mount(AudioAttachment, {
			props: { attachment: audio({ transcript_status: 'failed' }), actions: actions() }
		});
		await fireEvent.click(screen.getByTestId('audio-retry'));
		expect(await screen.findByTestId('audio-error')).toHaveTextContent('Already being written.');
	});

	it('Fix the words saves the edited text, notifies, and closes the editor', async () => {
		vi.mocked(setTranscript).mockResolvedValue(undefined as never);
		const a = actions();
		mount(AudioAttachment, { props: { attachment: done('Helo there'), actions: a } });
		await fireEvent.click(screen.getByTestId('audio-fix-words'));
		const box = screen.getByTestId('audio-words-edit') as HTMLTextAreaElement;
		expect(box.value).toBe('Helo there');
		await fireEvent.input(box, { target: { value: 'Hello there' } });
		await fireEvent.click(screen.getByTestId('audio-save-words'));
		await vi.waitFor(() => expect(screen.queryByTestId('audio-words-edit')).toBeNull());
		expect(setTranscript).toHaveBeenCalledWith('a1', 'Hello there');
		expect(a.onchanged).toHaveBeenCalledOnce();
	});

	it('keeps the editor open with kind copy when saving words fails (non-409)', async () => {
		vi.mocked(setTranscript).mockRejectedValue(new ApiError(500, 'boom internals'));
		const a = actions();
		mount(AudioAttachment, { props: { attachment: done('Hello'), actions: a } });
		await fireEvent.click(screen.getByTestId('audio-fix-words'));
		await fireEvent.click(screen.getByTestId('audio-save-words'));
		expect(await screen.findByTestId('audio-error')).toHaveTextContent(strings.voice.actionFailed);
		expect(screen.queryByText('boom internals')).toBeNull();
		expect(screen.getByTestId('audio-words-edit')).toBeInTheDocument();
		expect(a.onchanged).not.toHaveBeenCalled();
	});

	it('Remove trashes the recording and shows the removed note', async () => {
		vi.mocked(trashAttachment).mockResolvedValue(undefined as never);
		const a = actions();
		mount(AudioAttachment, { props: { attachment: done('Hello'), actions: a } });
		await fireEvent.click(screen.getByTestId('audio-remove'));
		expect(await screen.findByTestId('audio-removed')).toHaveTextContent(strings.voice.removed);
		expect(trashAttachment).toHaveBeenCalledWith('a1');
		expect(screen.queryByTestId('audio-player')).toBeNull();
		expect(a.onchanged).toHaveBeenCalledOnce();
	});

	it('Remove failure leaves the recording in place', async () => {
		vi.mocked(trashAttachment).mockRejectedValue(new Error('network'));
		mount(AudioAttachment, { props: { attachment: done('Hello'), actions: actions() } });
		await fireEvent.click(screen.getByTestId('audio-remove'));
		expect(await screen.findByTestId('audio-error')).toBeInTheDocument();
		expect(screen.getByTestId('audio-player')).toBeInTheDocument();
		expect(screen.queryByTestId('audio-removed')).toBeNull();
	});
});

describe('EntryArticle recordings', () => {
	it('lists audio attachments only', () => {
		const entry = toMirrorEntry(
			makeEntry({
				attachments: [makeAttachment({ id: 'p', kind: 'photo' }), audio()]
			})
		);
		mount(EntryArticle, {
			props: {
				entry,
				query: '',
				sparkedByLabel: 'You were asked',
				testIds: { article: 'article', body: 'body' },
				children: (() => {}) as never
			}
		});
		expect(screen.getAllByTestId('audio-attachment')).toHaveLength(1);
	});
});

describe('AudioAttachment busy states', () => {
	it.each([
		['audio-retry', 'audio-remove', retryTranscription, strings.busy.working],
		['audio-remove', 'audio-retry', trashAttachment, strings.busy.removing]
	])('marks only %s while it runs', async (pressed, other, call, label) => {
		vi.mocked(call).mockReturnValue(new Promise<never>(() => {}));
		mount(AudioAttachment, {
			props: { attachment: audio({ transcript_status: 'failed' }), actions: actions() }
		});

		await fireEvent.click(screen.getByTestId(pressed));

		expect(screen.getByTestId(pressed)).toHaveAttribute('data-busy');
		expect(screen.getByTestId(pressed)).toHaveTextContent(label);
		expect(screen.getByTestId(other)).toBeDisabled();
		expect(screen.getByTestId(other)).not.toHaveAttribute('data-busy');
	});
});
