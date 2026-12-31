import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchAdminFeatures, patchAdminFeatures } from '#lib/api/features.ts';
import { strings } from '#lib/strings.ts';
import Page from './+page.svelte';

vi.mock('#lib/api/features.ts', () => ({
	fetchAdminFeatures: vi.fn(),
	patchAdminFeatures: vi.fn(),
	fetchFeatures: vi.fn(() =>
		Promise.resolve({
			voice_recording: true,
			transcription: true,
			transcriber_missing: false
		})
	)
}));

const ALL_ON = {
	voice_recording: true,
	transcription_switch: true,
	transcription_host_ready: true,
	transcriber_missing: false,
	transcriber_last_contact_at: new Date().toISOString(),
	recordings_waiting: 0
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

	it('shows when the helper last checked in, and no warning while it is around', async () => {
		mount(Page);

		expect(await screen.findByTestId('helper-seen')).toHaveTextContent(
			strings.adminVoice.helperSeenToday
		);
		expect(screen.queryByTestId('helper-missing')).toBeNull();
		expect(screen.queryByTestId('recordings-waiting')).toBeNull();
		expect(screen.queryByTestId('helper-guide')).toBeNull();
	});

	it('says plainly when recordings wait and no helper is running', async () => {
		vi.mocked(fetchAdminFeatures).mockResolvedValue({
			...ALL_ON,
			transcriber_missing: true,
			transcriber_last_contact_at: null,
			recordings_waiting: 2
		});
		mount(Page);

		expect(await screen.findByTestId('helper-missing')).toBeInTheDocument();
		expect(screen.getByTestId('helper-seen')).toHaveTextContent(strings.adminVoice.helperNeverSeen);
		expect(screen.getByTestId('recordings-waiting')).toHaveTextContent('2 recordings are waiting');
		expect(screen.getByTestId('helper-guide')).toHaveAttribute(
			'href',
			expect.stringContaining('docs/ops/TRANSCRIPTION.md')
		);
	});

	it('takes the helper state from the save response, in both directions', async () => {
		vi.mocked(fetchAdminFeatures).mockResolvedValue({ ...ALL_ON, transcription_switch: false });
		vi.mocked(patchAdminFeatures)
			.mockResolvedValueOnce({ ...ALL_ON, transcriber_missing: true, recordings_waiting: 3 })
			.mockResolvedValueOnce({ ...ALL_ON, transcription_switch: false });
		mount(Page);

		const transcription = await screen.findByTestId('switch-transcription');
		await fireEvent.click(transcription);
		expect(await screen.findByTestId('helper-missing')).toBeInTheDocument();
		expect(screen.getByTestId('recordings-waiting')).toHaveTextContent('3 recordings are waiting');

		await fireEvent.click(transcription);
		await vi.waitFor(() => expect(screen.queryByTestId('helper-missing')).toBeNull());
		expect(screen.queryByTestId('helper-seen')).toBeNull();
	});

	it('says nothing about the helper while the switch is off', async () => {
		vi.mocked(fetchAdminFeatures).mockResolvedValue({ ...ALL_ON, transcription_switch: false });
		mount(Page);

		await screen.findByTestId('switch-transcription');
		expect(screen.queryByTestId('helper-seen')).toBeNull();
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
