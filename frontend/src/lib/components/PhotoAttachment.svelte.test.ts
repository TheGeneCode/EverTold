import { fireEvent, render as mount, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { setCaption, trashAttachment } from '#lib/api/attachments.ts';
import PhotoAttachment from '#lib/components/PhotoAttachment.svelte';
import { strings } from '#lib/strings.ts';
import { makeAttachment } from '#lib/sync/test-helpers.ts';

vi.mock('#lib/api/attachments.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/api/attachments.ts')>()),
	setCaption: vi.fn(),
	trashAttachment: vi.fn(),
	restoreAttachment: vi.fn()
}));

const photo = (over = {}) =>
	makeAttachment({ id: 'p1', width: 40, height: 30, caption: 'Ruth', ...over });
const actions = (over = {}) => ({
	online: true,
	onchanged: vi.fn(),
	onremoved: vi.fn(),
	onrestored: vi.fn(),
	...over
});

beforeEach(() => vi.clearAllMocks());

describe('PhotoAttachment', () => {
	it('taking a photo off marks that button only', async () => {
		let release!: () => void;
		const held = new Promise<void>((resolve) => (release = resolve));
		vi.mocked(trashAttachment).mockReturnValue(
			held as unknown as ReturnType<typeof trashAttachment>
		);
		mount(PhotoAttachment, { props: { attachment: photo(), actions: actions() } });
		const remove = screen.getByTestId('photo-remove');

		await fireEvent.click(remove);

		expect(remove).toHaveAttribute('data-busy');
		expect(remove).toHaveTextContent(strings.busy.removing);
		expect(screen.getByTestId('photo-caption-start')).toBeDisabled();
		expect(screen.getByTestId('photo-caption-start')).not.toHaveAttribute('data-busy');

		release();
		await waitFor(() => expect(remove).not.toHaveAttribute('data-busy'));
	});

	it('shows a Viewer the image box and caption with no buttons', () => {
		mount(PhotoAttachment, { props: { attachment: photo() } });

		const img = screen.getByTestId('photo-image');
		expect(img).toHaveAttribute('width', '40');
		expect(img).toHaveAttribute('height', '30');
		expect(img).toHaveAttribute('loading', 'lazy');
		expect(screen.getByTestId('photo-caption')).toHaveTextContent('Ruth');
		expect(screen.queryAllByRole('button')).toHaveLength(0);
	});

	it('falls back to generic alt text without a caption', () => {
		mount(PhotoAttachment, { props: { attachment: photo({ caption: null }) } });

		expect(screen.getByTestId('photo-image')).toHaveAttribute('alt', strings.photos.altFallback);
	});

	it('disables actions offline and says why', () => {
		mount(PhotoAttachment, {
			props: { attachment: photo(), actions: actions({ online: false }) }
		});

		expect(screen.getByTestId('photo-caption-start')).toBeDisabled();
		expect(screen.getByTestId('photo-remove')).toBeDisabled();
		expect(screen.getByTestId('photo-needs-connection')).toBeInTheDocument();
	});

	it('saves a caption and closes the editor', async () => {
		vi.mocked(setCaption).mockResolvedValue(photo());
		mount(PhotoAttachment, {
			props: { attachment: photo({ caption: null }), actions: actions() }
		});

		await fireEvent.click(screen.getByTestId('photo-caption-start'));
		await fireEvent.input(screen.getByTestId('photo-caption-edit'), { target: { value: 'Ruth' } });
		await fireEvent.click(screen.getByTestId('photo-caption-save'));

		await waitFor(() => expect(screen.queryByTestId('photo-caption-edit')).toBeNull());
		expect(setCaption).toHaveBeenCalledWith('p1', 'Ruth');
	});

	it('shows the offline kind line when the image fails offline', async () => {
		vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
		mount(PhotoAttachment, { props: { attachment: photo() } });

		await fireEvent.error(screen.getByTestId('photo-image'));

		expect(await screen.findByTestId('photo-unavailable')).toHaveTextContent(
			strings.photos.unavailableOffline
		);
	});

	it('retries the image when the browser comes back online after a failure', async () => {
		mount(PhotoAttachment, { props: { attachment: photo() } });
		const first = screen.getByTestId('photo-image');
		await fireEvent.error(first);
		await screen.findByTestId('photo-unavailable');

		window.dispatchEvent(new Event('online'));

		await waitFor(() => expect(screen.queryByTestId('photo-unavailable')).toBeNull());
		expect(screen.getByTestId('photo-image')).not.toBe(first);
	});

	it('saves a whitespace-only caption as null', async () => {
		vi.mocked(setCaption).mockResolvedValue(photo({ caption: null }));
		mount(PhotoAttachment, { props: { attachment: photo(), actions: actions() } });

		await fireEvent.click(screen.getByTestId('photo-caption-start'));
		await fireEvent.input(screen.getByTestId('photo-caption-edit'), { target: { value: '   ' } });
		await fireEvent.click(screen.getByTestId('photo-caption-save'));

		await waitFor(() => expect(setCaption).toHaveBeenCalledWith('p1', null));
	});

	it('keeps the photo and shows kind copy when taking it off fails', async () => {
		vi.mocked(trashAttachment).mockRejectedValue(new Error('boom'));
		const a = actions();
		mount(PhotoAttachment, { props: { attachment: photo(), actions: a } });

		await fireEvent.click(screen.getByTestId('photo-remove'));

		expect(await screen.findByTestId('photo-error')).toHaveTextContent(strings.photos.actionFailed);
		expect(a.onremoved).not.toHaveBeenCalled();
	});
});
