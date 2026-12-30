import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import EntryEditor from '#lib/components/EntryEditor.svelte';
import { preparePhoto } from '#lib/photos/prepare.ts';
import { db, toMirrorEntry } from '#lib/sync/db.ts';
import { makeAttachment, makeEntry } from '#lib/sync/test-helpers.ts';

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
});
