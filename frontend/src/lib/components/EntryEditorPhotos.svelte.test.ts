import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { liveQuery } from 'dexie';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import EntryEditor from '#lib/components/EntryEditor.svelte';
import { preparePhoto } from '#lib/photos/prepare.ts';
import { db, toMirrorEntry } from '#lib/sync/db.ts';
import { makeAttachment, makeEntry } from '#lib/sync/test-helpers.ts';
import { pointer } from '#lib/testing/pointer.ts';

/** Photo capture inside the editor: the EXIF date is offered, never applied silently. */

vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
vi.mock('#lib/api/features.ts', () => ({ fetchFeatures: vi.fn() }));
vi.mock('#lib/photos/prepare.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/photos/prepare.ts')>()),
	preparePhoto: vi.fn()
}));

function addPhoto(): Promise<boolean> {
	const files = [new File(['x'], 'a.jpg', { type: 'image/jpeg' })];
	return fireEvent.change(screen.getByTestId('photo-input'), { target: { files } });
}

beforeEach(async () => {
	vi.clearAllMocks();
	await db.entries.clear();
	await db.outbox.clear();
	await db.pendingUploads.clear();
	URL.createObjectURL = vi.fn(() => 'blob:photo');
	URL.revokeObjectURL = vi.fn();
	vi.mocked(preparePhoto).mockResolvedValue({
		blob: new Blob(['jpeg'], { type: 'image/jpeg' }),
		width: 4,
		height: 3,
		takenDate: '1998-06-20'
	});
});

describe('photos in the editor', () => {
	it('offers the photo date for an undated memory', async () => {
		mount(EntryEditor, { props: { entry: null, journalId: 'journal-1' } });
		await addPhoto();
		expect(await screen.findByTestId('photo-date-suggestion')).toBeInTheDocument();
	});

	it('accepting fills the picker and autosaves an exact date', async () => {
		mount(EntryEditor, { props: { entry: null, journalId: 'journal-1' } });
		await addPhoto();
		await fireEvent.click(await screen.findByTestId('photo-date-accept'));

		expect(screen.queryByTestId('photo-date-suggestion')).toBeNull();
		expect(await screen.findByTestId('memory-date-day')).toHaveValue('1998-06-20');
		await vi.waitFor(
			async () => {
				const ops = await db.outbox.toArray();
				expect(JSON.stringify(ops)).toContain('"occurred_precision":"exact"');
			},
			{ timeout: 5000 }
		);
	});

	it('a hand-set date withdraws the showing suggestion', async () => {
		mount(EntryEditor, { props: { entry: null, journalId: 'journal-1' } });
		await addPhoto();
		await screen.findByTestId('photo-date-suggestion');

		await fireEvent.click(screen.getByTestId('memory-date-mode-exact'));
		await fireEvent.input(screen.getByTestId('memory-date-day'), {
			target: { value: '2005-05-05' }
		});

		await vi.waitFor(() => expect(screen.queryByTestId('photo-date-suggestion')).toBeNull());
	});

	it('photo actions start disabled when opened offline and enable on reconnect', async () => {
		const onLine = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
		try {
			const entry = makeEntry({ id: 'entry-1', attachments: [makeAttachment()] });
			await db.entries.put(toMirrorEntry(entry));
			mount(EntryEditor, { props: { entry, journalId: 'journal-1' } });
			const remove = await screen.findByTestId('photo-remove');
			expect(remove).toBeDisabled();

			onLine.mockReturnValue(true);
			await fireEvent(window, new Event('online'));
			expect(remove).toBeEnabled();
		} finally {
			onLine.mockRestore();
		}
	});

	it('makes no suggestion for an already-dated memory', async () => {
		const entry = makeEntry({
			id: 'entry-1',
			occurred_precision: 'year',
			occurred_start: '1980-01-01'
		});
		mount(EntryEditor, { props: { entry, journalId: 'journal-1' } });
		await addPhoto();
		await screen.findByTestId('photo-status');
		expect(screen.queryByTestId('photo-date-suggestion')).toBeNull();
	});

	it('holds a photo and a recording that arrive mid-press until the lift', async () => {
		const entry = makeEntry({ id: 'entry-1' });
		await db.entries.put(toMirrorEntry(entry));
		mount(EntryEditor, { props: { entry, journalId: 'journal-1' } });

		pointer('pointerdown');
		const attachments = [makeAttachment({ id: 'p1' }), makeAttachment({ id: 'a1', kind: 'audio' })];
		await db.entries.put(toMirrorEntry(makeEntry({ id: 'entry-1', attachments })));
		// Wait until Dexie has delivered the new row, so the absence below is not just "too early".
		await new Promise<void>((done) => {
			const probe = liveQuery(() => db.entries.get('entry-1')).subscribe((row) => {
				if (row?.attachments?.length !== 2) return;
				setTimeout(() => {
					probe.unsubscribe();
					done();
				});
			});
		});
		expect(screen.queryByTestId('photo-image')).toBeNull();
		expect(screen.queryByTestId('audio-remove')).toBeNull();

		pointer('pointerup');
		pointer('click');
		expect(await screen.findByTestId('photo-image')).toBeInTheDocument();
		expect(await screen.findByTestId('audio-remove')).toBeInTheDocument();
	});

	it('accepting mid-press applies the date on screen, not one that arrived under the finger', async () => {
		mount(EntryEditor, { props: { entry: null, journalId: 'journal-1' } });
		await addPhoto();
		const accept = await screen.findByTestId('photo-date-accept');

		pointer('pointerdown', {}, accept);
		vi.mocked(preparePhoto).mockResolvedValue({
			blob: new Blob(['jpeg'], { type: 'image/jpeg' }),
			width: 4,
			height: 3,
			takenDate: '2005-05-05'
		});
		await addPhoto();
		await vi.waitFor(async () => expect(await db.pendingUploads.count()).toBe(2));
		await new Promise((done) => setTimeout(done, 50));
		pointer('pointerup', {}, accept);
		await fireEvent.click(accept);

		expect(await screen.findByTestId('memory-date-day')).toHaveValue('1998-06-20');
	});
});
