import { describe, expect, it } from 'vitest';
import { makeAttachment, makeEntry } from '#lib/sync/test-helpers.ts';
import {
	alreadyInBody,
	appendToBody,
	audioAttachments,
	formatDuration,
	transcriptView
} from '#lib/voice/transcript.ts';

describe('transcriptView', () => {
	it('covers every status', () => {
		const view = (
			transcript: string | null,
			transcript_status: 'none' | 'pending' | 'done' | 'failed'
		) => transcriptView({ transcript, transcript_status }, true, false);
		expect(view(null, 'none')).toBe('none');
		expect(view(null, 'pending')).toBe('working');
		expect(view('Hello', 'done')).toBe('words');
		expect(view('', 'done')).toBe('silent');
		expect(view(null, 'done')).toBe('silent');
		expect(view(null, 'failed')).toBe('failed');
	});

	it('parks pending but never hides existing words when transcription is off', () => {
		expect(transcriptView({ transcript: null, transcript_status: 'pending' }, false, false)).toBe(
			'none'
		);
		expect(transcriptView({ transcript: 'Hello', transcript_status: 'done' }, false, false)).toBe(
			'words'
		);
		expect(transcriptView({ transcript: null, transcript_status: 'failed' }, false, false)).toBe(
			'failed'
		);
	});

	it('only a pending recording changes when no Transcriber is around', () => {
		const view = (transcript_status: 'none' | 'pending' | 'done' | 'failed', on = true) =>
			transcriptView({ transcript: 'Hello', transcript_status }, on, true);
		expect(view('pending')).toBe('waiting');
		expect(view('pending', false)).toBe('none');
		expect(view('done')).toBe('words');
		expect(view('failed')).toBe('failed');
		expect(view('none')).toBe('none');
	});
});

describe('alreadyInBody', () => {
	it('ignores case, spacing and punctuation', () => {
		expect(
			alreadyInBody(
				'Intro.\n\nWe had  a LITTLE house,\nby the river!',
				'we had a little house by the river'
			)
		).toBe(true);
	});
	it('is false for unrelated or empty words', () => {
		expect(alreadyInBody('Something else entirely.', 'We had a little house')).toBe(false);
		expect(alreadyInBody('anything', '')).toBe(false);
	});
});

describe('appendToBody', () => {
	it('uses the words alone for an empty body', () => {
		expect(appendToBody('', ' Words. ')).toBe('Words.');
	});
	it('adds a paragraph to a non-empty body', () => {
		expect(appendToBody('Hello.  \n', 'Words.')).toBe('Hello.\n\nWords.');
	});
});

describe('formatDuration', () => {
	it('formats m:ss and passes null through', () => {
		expect(formatDuration(0)).toBe('0:00');
		expect(formatDuration(59_999)).toBe('0:59');
		expect(formatDuration(61_000)).toBe('1:01');
		expect(formatDuration(null)).toBeNull();
	});
});

describe('audioAttachments', () => {
	it('keeps audio only, ordered by position then created_at', () => {
		const entry = makeEntry({
			attachments: [
				makeAttachment({ id: 'photo', kind: 'photo' }),
				makeAttachment({ id: 'b', kind: 'audio', position: 1 }),
				makeAttachment({
					id: 'a2',
					kind: 'audio',
					position: 0,
					created_at: '2026-02-01T00:00:00Z'
				}),
				makeAttachment({ id: 'a1', kind: 'audio', position: 0, created_at: '2026-01-01T00:00:00Z' })
			]
		});
		expect(audioAttachments(entry).map((a) => a.id)).toEqual(['a1', 'a2', 'b']);
	});
});
