import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import PendingRecordings from '#lib/components/PendingRecordings.svelte';
import { db, type PendingUpload } from '#lib/sync/db.ts';
import { strings } from '#lib/strings.ts';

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

describe('PendingRecordings', () => {
	it('offers release only after a copy is saved', async () => {
		await db.pendingUploads.put(row({ state: 'stuck', last_status: 413, attempts: 1 }));
		mount(PendingRecordings, { props: { entryId: 'entry-1', refreshKey: 0 } });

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
		mount(PendingRecordings, { props: { entryId: 'entry-1', refreshKey: 0 } });

		expect(await screen.findByText(strings.voice.waitingToSend)).toBeInTheDocument();
		await fireEvent.click(screen.getByTestId('pending-save-copy'));
		expect(screen.queryByTestId('pending-release')).toBeNull();
	});

	it('renders nothing without an entry or rows', () => {
		mount(PendingRecordings, { props: { entryId: null, refreshKey: 0 } });
		expect(screen.queryByTestId('pending-recordings')).toBeNull();
	});
});
