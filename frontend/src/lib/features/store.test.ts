import { describe, expect, it } from 'vitest';
import {
	DEFAULT_FEATURES,
	FEATURES_CACHE_KEY,
	parseFeatures,
	refreshFeatureState,
	serialiseFeatures,
	type FeatureStorage
} from '#lib/features/cache.ts';

function memoryStorage(initial: Record<string, string> = {}): FeatureStorage {
	const data = new Map(Object.entries(initial));
	return {
		getItem: (key) => data.get(key) ?? null,
		setItem: (key, value) => void data.set(key, value)
	};
}

describe('feature cache', () => {
	it('defaults on with an empty cache', () => {
		expect(parseFeatures(null)).toEqual(DEFAULT_FEATURES);
	});

	it('falls back to on for a corrupt cache string', () => {
		expect(parseFeatures('{not json')).toEqual(DEFAULT_FEATURES);
		expect(parseFeatures('42')).toEqual(DEFAULT_FEATURES);
		expect(parseFeatures('{"voiceRecording":"no"}')).toEqual(DEFAULT_FEATURES);
	});

	it('round-trips a cached value', () => {
		const off = { voiceRecording: false, transcription: true, transcriberMissing: true };
		expect(parseFeatures(serialiseFeatures(off))).toEqual(off);
	});

	it('reads a cache written before the Transcriber state existed', () => {
		expect(parseFeatures('{"voiceRecording":false,"transcription":true}')).toEqual({
			voiceRecording: false,
			transcription: true,
			transcriberMissing: false
		});
	});
});

describe('refreshFeatureState', () => {
	it('keeps the current (cached) value when the fetch fails', async () => {
		const cached = { voiceRecording: false, transcription: false, transcriberMissing: true };
		const storage = memoryStorage({ [FEATURES_CACHE_KEY]: serialiseFeatures(cached) });
		const next = await refreshFeatureState(
			() => Promise.reject(new Error('offline')),
			storage,
			parseFeatures(storage.getItem(FEATURES_CACHE_KEY))
		);
		expect(next).toEqual(cached);
	});

	it('adopts and caches the server answer', async () => {
		const storage = memoryStorage();
		const next = await refreshFeatureState(
			() =>
				Promise.resolve({
					voice_recording: false,
					transcription: true,
					transcriber_missing: true
				}),
			storage,
			DEFAULT_FEATURES
		);
		expect(next).toEqual({
			voiceRecording: false,
			transcription: true,
			transcriberMissing: true
		});
		expect(parseFeatures(storage.getItem(FEATURES_CACHE_KEY))).toEqual(next);
	});
});
