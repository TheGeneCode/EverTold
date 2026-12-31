import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import EntryKeepsakeActions from '#lib/components/EntryKeepsakeActions.svelte';
import { downloadArchive, entryExportUrl } from '#lib/api/export.ts';
import { strings } from '#lib/strings.ts';

vi.mock('#lib/api/export.ts', () => ({
	downloadArchive: vi.fn(),
	entryExportUrl: (id: string) => `/export/${id}`
}));

describe('EntryKeepsakeActions', () => {
	beforeEach(() => {
		vi.mocked(downloadArchive).mockReset();
	});

	it('a second tap while preparing does not download twice', async () => {
		let release!: () => void;
		const held = new Promise<void>((resolve) => (release = resolve));
		vi.mocked(downloadArchive).mockReturnValue(held);
		render(EntryKeepsakeActions, { props: { entryId: 'e1' } });
		const button = screen.getByTestId('entry-export');

		await fireEvent.click(button);
		await fireEvent.click(button);

		expect(downloadArchive).toHaveBeenCalledTimes(1);
		expect(button).toHaveAttribute('data-busy');
		expect(button).toHaveTextContent(strings.exportArchive.working);

		release();
		await waitFor(() => expect(button).toHaveTextContent(strings.exportArchive.entrySave));
		expect(button).not.toHaveAttribute('data-busy');
	});

	it('saves the single entry as a file', async () => {
		vi.mocked(downloadArchive).mockResolvedValue(undefined);
		render(EntryKeepsakeActions, { props: { entryId: 'e1' } });

		await fireEvent.click(screen.getByTestId('entry-export'));

		expect(downloadArchive).toHaveBeenCalledWith(entryExportUrl('e1'), 'memory.zip');
		expect(screen.queryByRole('status')).toBeNull();
	});

	it('shows kind copy on failure and clears it on a successful retry', async () => {
		vi.mocked(downloadArchive)
			.mockRejectedValueOnce(new Error('offline'))
			.mockResolvedValueOnce(undefined);
		render(EntryKeepsakeActions, { props: { entryId: 'e1' } });

		await fireEvent.click(screen.getByTestId('entry-export'));
		await waitFor(() =>
			expect(screen.getByRole('status').textContent).toContain(strings.errors.generic)
		);

		await fireEvent.click(screen.getByTestId('entry-export'));
		await waitFor(() => expect(screen.queryByRole('status')).toBeNull());
	});
});
