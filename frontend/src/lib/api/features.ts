import { request } from '#lib/api/client.ts';

/** Mirrors `FeaturesOut`: the effective values any signed-in person sees. */
export interface Features {
	voice_recording: boolean;
	transcription: boolean;
	/** Recordings wait and no Transcriber has called for a long time. */
	transcriber_missing: boolean;
}

/** Mirrors `AdminFeaturesOut`: the Steward's raw choices, host readiness, Transcriber state. */
export interface AdminFeatures {
	voice_recording: boolean;
	transcription_switch: boolean;
	transcription_host_ready: boolean;
	transcriber_missing: boolean;
	/** ISO time of its last call; null when none ever called. */
	transcriber_last_contact_at: string | null;
	recordings_waiting: number;
}

/** Mirrors `AdminFeaturesPatch`: only the keys present change. */
export interface AdminFeaturesPatch {
	voice_recording?: boolean;
	transcription_switch?: boolean;
}

export function fetchFeatures(): Promise<Features> {
	return request<Features>('/features');
}

export function fetchAdminFeatures(): Promise<AdminFeatures> {
	return request<AdminFeatures>('/admin/features');
}

export function patchAdminFeatures(patch: AdminFeaturesPatch): Promise<AdminFeatures> {
	return request<AdminFeatures>('/admin/features', { method: 'PATCH', body: patch });
}
