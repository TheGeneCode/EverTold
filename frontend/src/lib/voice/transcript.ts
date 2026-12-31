import { attachmentsOfKind, type Attachment } from '#lib/api/attachments.ts';
import type { Entry } from '#lib/api/entries.ts';
import { formatClock } from '#lib/voice/clock.ts';

export type TranscriptView = 'none' | 'working' | 'waiting' | 'words' | 'silent' | 'failed';

/**
 * What the words area of a recording should say.
 *
 * `pending` only reads as "working" while the Steward's transcription switch is on: with it off
 * the job is parked, not running, so promising "we're writing it down" would be a lie that never
 * resolves. With the switch on but no Transcriber around, it reads as "waiting": the words will
 * come, but not soon. Existing words are shown whatever either says — they are never hidden.
 */
export function transcriptView(
	a: Pick<Attachment, 'transcript' | 'transcript_status'>,
	transcriptionOn: boolean,
	transcriberMissing: boolean
): TranscriptView {
	switch (a.transcript_status) {
		case 'pending':
			if (!transcriptionOn) return 'none';
			return transcriberMissing ? 'waiting' : 'working';
		case 'done':
			return (a.transcript ?? '').trim() === '' ? 'silent' : 'words';
		case 'failed':
			return 'failed';
		default:
			return 'none';
	}
}

/** Lowercase, collapse whitespace, strip punctuation — for "are these words already here?". */
export function normaliseForCompare(text: string): string {
	return text
		.toLowerCase()
		.replace(/[^\p{L}\p{N}\s]/gu, '')
		.replace(/\s+/g, ' ')
		.trim();
}

/** True when the normalised body already contains the normalised transcript. */
export function alreadyInBody(body: string, transcript: string): boolean {
	const wanted = normaliseForCompare(transcript);
	if (wanted === '') return false;
	return normaliseForCompare(body).includes(wanted);
}

/** An empty body becomes the transcript; otherwise it is added as a new paragraph. */
export function appendToBody(body: string, transcript: string): string {
	if (body.trim() === '') return transcript.trim();
	return `${body.trimEnd()}\n\n${transcript.trim()}`;
}

/** `61_000` → `'1:01'`; unknown → `null`. Shares the recorder's `m:ss` formatter. */
export function formatDuration(ms: number | null): string | null {
	return ms === null ? null : formatClock(ms);
}

/** The entry's recordings in display order: by position, then oldest first. */
export function audioAttachments(entry: Pick<Entry, 'attachments'>): Attachment[] {
	return attachmentsOfKind(entry, 'audio');
}
