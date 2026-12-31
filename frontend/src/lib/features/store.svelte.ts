import { untrack } from 'svelte';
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
	},
	get transcriberMissing(): boolean {
		return state.transcriberMissing;
	}
};

/**
 * Refresh from the server at app start and after each sync cycle. Never throws.
 *
 * Reads `state` untracked: the root layout calls this from inside the `$effect` that starts the
 * sync engine, and a tracked read would make every refresh re-run that effect — restart the
 * engine, sync, refresh again — an endless loop that flooded `/api/features` and tripped the
 * sync rate limit.
 */
export async function refreshFeatures(): Promise<void> {
	const current = untrack(() => state);
	state = await refreshFeatureState(fetchFeatures, storage(), current);
}
