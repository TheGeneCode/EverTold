import { flushSync } from 'svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { fetchFeatures } from '#lib/api/features.ts';
import { features, refreshFeatures } from '#lib/features/store.svelte.ts';

vi.mock('#lib/api/features.ts', () => ({ fetchFeatures: vi.fn() }));

afterEach(() => {
	vi.clearAllMocks();
});

describe('refreshFeatures inside an $effect', () => {
	it('does not make the calling effect depend on the features state', async () => {
		// A fresh object each call: if the read were tracked, every write would re-run the effect
		// (the layout's engine-restart loop) and fetchFeatures would be called without bound.
		vi.mocked(fetchFeatures).mockImplementation(() =>
			Promise.resolve({ voice_recording: false, transcription: true, transcriber_missing: true })
		);
		let runs = 0;
		const stop = $effect.root(() => {
			$effect(() => {
				runs += 1;
				void refreshFeatures();
			});
		});
		try {
			flushSync();
			await vi.waitFor(() => expect(features.voiceRecording).toBe(false));
			flushSync();
			await Promise.resolve();
			flushSync();
			expect(runs).toBe(1);
			expect(fetchFeatures).toHaveBeenCalledTimes(1);
			expect(features.transcription).toBe(true);
			expect(features.transcriberMissing).toBe(true);
		} finally {
			stop();
		}
	});
});
