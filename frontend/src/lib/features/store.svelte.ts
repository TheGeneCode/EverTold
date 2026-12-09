import { fetchFeatures } from '#lib/api/features.ts';
import {
	DEFAULT_FEATURES,
	FEATURES_CACHE_KEY,
	parseFeatures,
	refreshFeatureState,
	type FeatureState,
	type FeatureStorage
} from '#lib/features/cache.ts';

function storage(): FeatureStorage | null {
	try {
		return typeof localStorage === 'undefined' ? null : localStorage;
	} catch {
		return null;
	}
}

function initial(): FeatureState {
	try {
		return parseFeatures(storage()?.getItem(FEATURES_CACHE_KEY) ?? null);
	} catch {
		return { ...DEFAULT_FEATURES };
	}
}

let state = $state<FeatureState>(initial());

/**
 * The Steward's switches as this device last heard them. Defaults on, restored from
 * localStorage so an offline start does not flash the recorder on and off.
 */
export const features = {
	get voiceRecording(): boolean {
		return state.voiceRecording;
	},
	get transcription(): boolean {
		return state.transcription;
	}
};

/** Refresh from the server at app start and after each sync cycle. Never throws. */
export async function refreshFeatures(): Promise<void> {
	state = await refreshFeatureState(fetchFeatures, storage(), state);
}
