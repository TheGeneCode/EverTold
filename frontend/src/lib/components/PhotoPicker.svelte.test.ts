import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import PhotoPicker from '#lib/components/PhotoPicker.svelte';
import { PhotoUnreadableError, preparePhoto } from '#lib/photos/prepare.ts';
import { db } from '#lib/sync/db.ts';
import { strings } from '#lib/strings.ts';

vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('#lib/photos/prepare.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/photos/prepare.ts')>()),
	preparePhoto: vi.fn()
}));

function prepared(takenDate: string | null = null) {
	return {
		blob: new Blob(['jpeg'], { type: 'image/jpeg' }),
		width: 4,
		height: 3,
		takenDate
	};
}

function pick(...names: string[]): Promise<boolean> {
	const files = names.map((n) => new File(['x'], n, { type: 'image/jpeg' }));
	return fireEvent.change(screen.getByTestId('photo-input'), { target: { files } });
}

beforeEach(async () => {
	vi.clearAllMocks();
	await db.pendingUploads.clear();
});

describe('PhotoPicker', () => {
	it('queues a prepared photo for the entry', async () => {
		vi.mocked(preparePhoto).mockResolvedValue(prepared());
		const ensureEntry = vi.fn(() => Promise.resolve('e1'));
		const onqueued = vi.fn();
		mount(PhotoPicker, { props: { ensureEntry, onqueued } });

		await pick('a.jpg');

		expect(await screen.findByText(strings.photos.added(1))).toBeInTheDocument();
		const rows = await db.pendingUploads.toArray();
		expect(rows).toHaveLength(1);
		expect(rows[0]).toMatchObject({ entry_id: 'e1', width: 4, height: 3 });
		expect(onqueued).toHaveBeenCalledOnce();
	});

	it('creates no entry for an unreadable file', async () => {
		vi.mocked(preparePhoto).mockRejectedValue(new PhotoUnreadableError());
		const ensureEntry = vi.fn(() => Promise.resolve('e1'));
		mount(PhotoPicker, { props: { ensureEntry } });

		await pick('a.heic');

		expect(await screen.findByTestId('photo-error')).toHaveTextContent(strings.photos.unreadable);
		expect(ensureEntry).not.toHaveBeenCalled();
		expect(await db.pendingUploads.count()).toBe(0);
	});

	it('keeps going after one bad file in a batch', async () => {
		vi.mocked(preparePhoto)
			.mockResolvedValueOnce(prepared())
			.mockRejectedValueOnce(new PhotoUnreadableError())
			.mockResolvedValueOnce(prepared());
		mount(PhotoPicker, { props: { ensureEntry: () => Promise.resolve('e1') } });

		await pick('a.jpg', 'b.heic', 'c.jpg');

		expect(await screen.findByText(strings.photos.added(2))).toBeInTheDocument();
		expect(screen.getByTestId('photo-error')).toHaveTextContent(strings.photos.unreadable);
		expect(await db.pendingUploads.count()).toBe(2);
	});

	it('shows the generic failure and re-enables when entry creation throws', async () => {
		vi.spyOn(console, 'error').mockImplementation(() => {});
		vi.mocked(preparePhoto).mockResolvedValue(prepared());
		const ensureEntry = vi.fn(() => Promise.reject(new Error('boom')));
		mount(PhotoPicker, { props: { ensureEntry } });

		await pick('a.jpg');

		const alert = await screen.findByTestId('photo-error');
		expect(alert).toHaveTextContent(strings.photos.addFailed);
		expect(alert).not.toHaveTextContent(strings.photos.unreadable);
		expect(screen.getByTestId('photo-add')).toBeEnabled();
		expect(await db.pendingUploads.count()).toBe(0);
	});

	it('reports the first date found even when the first photo has none', async () => {
		vi.mocked(preparePhoto)
			.mockResolvedValueOnce(prepared(null))
			.mockResolvedValueOnce(prepared('2001-01-01'));
		const ontakendate = vi.fn();
		mount(PhotoPicker, { props: { ensureEntry: () => Promise.resolve('e1'), ontakendate } });

		await pick('a.jpg', 'b.jpg');

		await screen.findByText(strings.photos.added(2));
		expect(ontakendate).toHaveBeenCalledOnce();
		expect(ontakendate).toHaveBeenCalledWith('2001-01-01');
	});

	it('reports only the first taken date of a batch', async () => {
		vi.mocked(preparePhoto)
			.mockResolvedValueOnce(prepared('1998-06-20'))
			.mockResolvedValueOnce(prepared('2001-01-01'));
		const ontakendate = vi.fn();
		mount(PhotoPicker, { props: { ensureEntry: () => Promise.resolve('e1'), ontakendate } });

		await pick('a.jpg', 'b.jpg');

		await screen.findByText(strings.photos.added(2));
		expect(ontakendate).toHaveBeenCalledOnce();
		expect(ontakendate).toHaveBeenCalledWith('1998-06-20');
	});
});
