import { fireEvent, render as mount, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { restoreAttachment, trashAttachment } from '#lib/api/attachments.ts';
import PhotoList from '#lib/components/PhotoList.svelte';
import { makeAttachment } from '#lib/sync/test-helpers.ts';

vi.mock('#lib/api/attachments.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/api/attachments.ts')>()),
	setCaption: vi.fn(),
	trashAttachment: vi.fn(),
	restoreAttachment: vi.fn()
}));

const p1 = makeAttachment({ id: 'p1' });

beforeEach(() => vi.clearAllMocks());

describe('PhotoList', () => {
	it('renders nothing without photos', () => {
		mount(PhotoList, { props: { photos: [] } });

		expect(screen.queryByTestId('photo-list')).toBeNull();
	});

	it('keeps a removed photo with its undo after it leaves photos', async () => {
		vi.mocked(trashAttachment).mockResolvedValue(p1);
		const view = mount(PhotoList, {
			props: { photos: [p1], actions: { online: true, onchanged: vi.fn() } }
		});

		await fireEvent.click(screen.getByTestId('photo-remove'));
		await screen.findByTestId('photo-removed');
		await view.rerender({ photos: [], actions: { online: true, onchanged: vi.fn() } });

		expect(screen.getByTestId('photo-removed')).toBeInTheDocument();
		expect(screen.getByTestId('photo-put-back')).toBeInTheDocument();
	});

	it('puts a photo back and tells the editor', async () => {
		vi.mocked(trashAttachment).mockResolvedValue(p1);
		vi.mocked(restoreAttachment).mockResolvedValue(p1);
		const onchanged = vi.fn();
		mount(PhotoList, { props: { photos: [p1], actions: { online: true, onchanged } } });

		await fireEvent.click(screen.getByTestId('photo-remove'));
		await fireEvent.click(await screen.findByTestId('photo-put-back'));

		await waitFor(() => expect(screen.queryByTestId('photo-removed')).toBeNull());
		expect(restoreAttachment).toHaveBeenCalledWith('p1');
		expect(onchanged).toHaveBeenCalled();
	});
});
