import type { Features } from '#lib/api/features.ts';

/** What a device believes about the Steward's switches (default ON, like the server) and
 * whether anything is around to write recordings down. */
export interface FeatureState {
	voiceRecording: boolean;
	transcription: boolean;
	transcriberMissing: boolean;
}

export const FEATURES_CACHE_KEY = 'evertold.features.v1';

export const DEFAULT_FEATURES: FeatureState = {
	voiceRecording: true,
	transcription: true,
	transcriberMissing: false
};

/** Minimal slice of `Storage`, so tests need no DOM. */
export interface FeatureStorage {
	getItem(key: string): string | null;
	setItem(key: string, value: string): void;
}

/** Parses the cached string. Anything missing or corrupt falls back to its default. */
export function parseFeatures(raw: string | null): FeatureState {
	if (raw === null) return { ...DEFAULT_FEATURES };
	try {
		const value: unknown = JSON.parse(raw);
		if (typeof value !== 'object' || value === null) return { ...DEFAULT_FEATURES };
		const record = value as Record<string, unknown>;
		return {
			voiceRecording:
				typeof record.voiceRecording === 'boolean'
					? record.voiceRecording
					: DEFAULT_FEATURES.voiceRecording,
			transcription:
				typeof record.transcription === 'boolean'
					? record.transcription
					: DEFAULT_FEATURES.transcription,
			transcriberMissing:
				typeof record.transcriberMissing === 'boolean'
					? record.transcriberMissing
					: DEFAULT_FEATURES.transcriberMissing
		};
	} catch {
		return { ...DEFAULT_FEATURES };
	}
}

export function serialiseFeatures(state: FeatureState): string {
	return JSON.stringify(state);
}

export function fromWire(wire: Features): FeatureState {
	return {
		voiceRecording: wire.voice_recording,
		transcription: wire.transcription,
		transcriberMissing: wire.transcriber_missing
	};
}

/**
 * Asks the server and caches the answer. A failed fetch (offline) returns `current`
 * untouched, so an offline start keeps the last known value instead of flashing the recorder.
 */
export async function refreshFeatureState(
	fetchOnce: () => Promise<Features>,
	storage: FeatureStorage | null,
	current: FeatureState
): Promise<FeatureState> {
	try {
		const next = fromWire(await fetchOnce());
		try {
			storage?.setItem(FEATURES_CACHE_KEY, serialiseFeatures(next));
		} catch {
			// Storage full or blocked: the in-memory value is still right.
		}
		return next;
	} catch {
		return current;
	}
}
