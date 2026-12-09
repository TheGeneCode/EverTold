import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchAdminFeatures, patchAdminFeatures } from '#lib/api/features.ts';
import { strings } from '#lib/strings.ts';
import Page from './+page.svelte';

vi.mock('#lib/api/features.ts', () => ({
	fetchAdminFeatures: vi.fn(),
	patchAdminFeatures: vi.fn(),
	fetchFeatures: vi.fn(() => Promise.resolve({ voice_recording: true, transcription: true }))
}));

const ALL_ON = {
	voice_recording: true,
	transcription_switch: true,
	transcription_host_ready: true
};

beforeEach(() => {
	vi.clearAllMocks();
	vi.mocked(fetchAdminFeatures).mockResolvedValue(ALL_ON);
});

describe('admin voice page', () => {
	it('shows both switches on by default and saves only the toggled key', async () => {
		vi.mocked(patchAdminFeatures).mockResolvedValue({ ...ALL_ON, voice_recording: false });
		mount(Page);

		const recording = await screen.findByTestId('switch-voice-recording');
		expect(recording).toBeChecked();
		expect(screen.getByTestId('switch-transcription')).toBeChecked();
		expect(screen.queryByTestId('host-not-ready')).toBeNull();

		await fireEvent.click(recording);
		await vi.waitFor(() =>
			expect(patchAdminFeatures).toHaveBeenCalledExactlyOnceWith({ voice_recording: false })
		);
		expect(await screen.findByText(strings.adminVoice.saved)).toBeInTheDocument();
	});

	it('explains the transcription switch when the host cannot transcribe', async () => {
		vi.mocked(fetchAdminFeatures).mockResolvedValue({ ...ALL_ON, transcription_host_ready: false });
		mount(Page);

		expect(await screen.findByTestId('host-not-ready')).toBeInTheDocument();
		expect(screen.getByTestId('switch-transcription')).toBeEnabled();
	});

	it('reverts the switch and shows kind copy when saving fails', async () => {
		vi.mocked(patchAdminFeatures).mockRejectedValue(new Error('offline'));
		mount(Page);

		const recording = await screen.findByTestId('switch-voice-recording');
		await fireEvent.click(recording);

		expect(await screen.findByText(strings.adminVoice.saveFailed)).toBeInTheDocument();
		expect(recording).toBeChecked();
	});
});
