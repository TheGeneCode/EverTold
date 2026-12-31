import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import PendingUploads from '#lib/components/PendingUploads.svelte';
import { db, type PendingUpload } from '#lib/sync/db.ts';
import { strings } from '#lib/strings.ts';
import { pointer } from '#lib/testing/pointer.ts';

/** A stuck recording is never deleted by anything but the person, and only after a saved copy. */

function row(overrides: Partial<PendingUpload>): PendingUpload {
	return {
		id: 'upload-1',
		entry_id: 'entry-1',
		person_id: null,
		blob: new Blob(['abc'], { type: 'audio/webm' }),
		mime: 'audio/webm',
		filename: 'recording-2026-12-09.webm',
		duration_ms: 65_000,
		created_at: '2026-12-09T10:00:00.000Z',
		state: 'queued',
		attempts: 0,
		last_status: null,
		...overrides
	};
}

beforeEach(async () => {
	await db.pendingUploads.clear();
	URL.createObjectURL = vi.fn(() => 'blob:recording');
	URL.revokeObjectURL = vi.fn();
});

describe('PendingUploads', () => {
	it('offers release only after a copy is saved', async () => {
		await db.pendingUploads.put(row({ state: 'stuck', last_status: 413, attempts: 1 }));
		mount(PendingUploads, { props: { entryId: 'entry-1', refreshKey: 0 } });

		expect(await screen.findByText(strings.voice.stuck.tooBig)).toBeInTheDocument();
		expect(screen.queryByTestId('pending-release')).toBeNull();

		// jsdom does not navigate on a download link; the click is what unlocks the button.
		await fireEvent.click(screen.getByTestId('pending-save-copy'));
		const release = await screen.findByTestId('pending-release');
		await fireEvent.click(release);
		await vi.waitFor(async () => expect(await db.pendingUploads.count()).toBe(0));
	});

	it('shows waiting copy for a queued row and never offers release', async () => {
		await db.pendingUploads.put(row({}));
		mount(PendingUploads, { props: { entryId: 'entry-1', refreshKey: 0 } });

		expect(await screen.findByText(strings.voice.waitingToSend)).toBeInTheDocument();
		await fireEvent.click(screen.getByTestId('pending-save-copy'));
		expect(screen.queryByTestId('pending-release')).toBeNull();
	});

	it('renders nothing without an entry or rows', () => {
		mount(PendingUploads, { props: { entryId: null, refreshKey: 0 } });
		expect(screen.queryByTestId('pending-uploads')).toBeNull();
	});

	it('renders a queued photo as an image, not an audio player', async () => {
		await db.pendingUploads.put(
			row({
				blob: new Blob(['abc'], { type: 'image/jpeg' }),
				mime: 'image/jpeg',
				filename: 'photo-2026-12-09.jpg',
				duration_ms: null,
				width: 4,
				height: 3
			})
		);
		const { container } = mount(PendingUploads, { props: { entryId: 'entry-1', refreshKey: 0 } });

		expect(await screen.findByTestId('pending-photo')).toBeInTheDocument();
		expect(screen.getByAltText(strings.photos.pendingAlt)).toBeInTheDocument();
		expect(container.querySelector('audio')).toBeNull();
	});

	it('explains a stuck photo with photo copy', async () => {
		await db.pendingUploads.put(
			row({
				blob: new Blob(['abc'], { type: 'image/jpeg' }),
				mime: 'image/jpeg',
				filename: 'photo-2026-12-09.jpg',
				duration_ms: null,
				state: 'stuck',
				last_status: 409
			})
		);
		mount(PendingUploads, { props: { entryId: 'entry-1', refreshKey: 0 } });
		expect(await screen.findByText(strings.photos.stuck.full)).toBeInTheDocument();
	});

	it('keeps an uploaded row in place until the finger lifts', async () => {
		await db.pendingUploads.put(row({}));
		mount(PendingUploads, { props: { entryId: 'entry-1', refreshKey: 0 } });
		await screen.findByTestId('pending-recording');

		pointer('pointerdown');
		await db.pendingUploads.delete('upload-1');
		await new Promise((done) => setTimeout(done, 50));
		expect(screen.getByTestId('pending-recording')).toBeInTheDocument();

		pointer('pointerup');
		pointer('click');
		await vi.waitFor(() => expect(screen.queryByTestId('pending-uploads')).toBeNull());
	});

	it("does not revoke a held row's blob URL while it is still on screen", async () => {
		await db.pendingUploads.put(row({}));
		mount(PendingUploads, { props: { entryId: 'entry-1', refreshKey: 0 } });
		await screen.findByTestId('pending-recording');

		pointer('pointerdown');
		await db.pendingUploads.delete('upload-1');
		await new Promise((done) => setTimeout(done, 50));
		expect(URL.revokeObjectURL).not.toHaveBeenCalled();

		pointer('pointerup');
		pointer('click');
		await vi.waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:recording'));
	});
});
