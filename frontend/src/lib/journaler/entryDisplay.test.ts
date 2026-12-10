import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { Entry, EntryStatus, Visibility } from '#lib/api/entries.ts';
import {
	calendarDateLabel,
	confirmationFor,
	entryBadge,
	entryHeading,
	entryPreview,
	memoryDateSummary
} from './entryDisplay';
import { strings } from '#lib/strings.ts';

function entry(overrides: Partial<Entry> = {}): Entry {
	return {
		id: 'entry-1',
		journal_id: 'journal-1',
		title: null,
		body: '',
		status: 'published' as EntryStatus,
		visibility: 'standing' as Visibility,
		occurred_precision: 'unknown',
		occurred_start: null,
		occurred_end: null,
		era_label: null,
		answered_prompt_id: null,
		answered_prompt_text: null,
		conflict_of_entry_id: null,
		attachments: [],
		created_at: '2026-07-21T10:00:00Z',
		updated_at: '2026-07-21T10:00:00Z',
		deleted_at: null,
		rev: 1,
		...overrides
	};
}

describe('entryBadge', () => {
	it('marks a draft', () => {
		const badge = entryBadge(entry({ status: 'draft', visibility: 'standing' }));
		expect(badge).toEqual({ label: strings.journal.badgeDraft, testId: 'badge-draft' });
	});

	it('prefers draft over private', () => {
		// The writer needs "not saved yet" more than they need the audience, and an
		// unpublished entry's audience has not taken effect anyway.
		const badge = entryBadge(entry({ status: 'draft', visibility: 'private' }));
		expect(badge?.label).toBe(strings.journal.badgeDraft);
	});

	it('prefers draft over custom', () => {
		const badge = entryBadge(entry({ status: 'draft', visibility: 'custom' }));
		expect(badge?.label).toBe(strings.journal.badgeDraft);
	});

	it('marks a published private entry', () => {
		const badge = entryBadge(entry({ status: 'published', visibility: 'private' }));
		expect(badge).toEqual({ label: strings.journal.badgePrivate, testId: 'badge-private' });
	});

	it('marks a published custom entry', () => {
		const badge = entryBadge(entry({ status: 'published', visibility: 'custom' }));
		expect(badge).toEqual({ label: strings.journal.badgeCustom, testId: 'badge-custom' });
	});

	it('is null for the ordinary case', () => {
		expect(entryBadge(entry({ status: 'published', visibility: 'standing' }))).toBeNull();
	});
});

describe('entryHeading', () => {
	it('falls back for a null title', () => {
		expect(entryHeading(entry({ title: null }))).toBe(strings.journal.untitled);
	});

	it('falls back for a whitespace title', () => {
		expect(entryHeading(entry({ title: '   ' }))).toBe(strings.journal.untitled);
	});

	it('falls back for an empty string title', () => {
		// Distinct from the whitespace case above: '' never reaches `.trim()`'s output
		// via collapsing, it is empty going in.
		expect(entryHeading(entry({ title: '' }))).toBe(strings.journal.untitled);
	});

	it('uses a real title', () => {
		expect(entryHeading(entry({ title: 'The barn fire' }))).toBe('The barn fire');
	});

	it('keeps a title that is only punctuation', () => {
		// Not empty, so it is the writer's choice and is shown as typed.
		expect(entryHeading(entry({ title: '???' }))).toBe('???');
	});
});

describe('entryPreview', () => {
	it('collapses whitespace', () => {
		expect(entryPreview(entry({ body: 'a\n\n  b' }))).toBe('a b');
	});

	it('truncates on a word boundary', () => {
		const body = 'lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod'.repeat(4);
		const preview = entryPreview(entry({ body }), 20);
		expect(preview.endsWith('…')).toBe(true);
		expect(preview.length).toBeLessThanOrEqual(21);
		// Cut on a space, so the last word is whole rather than sliced mid-syllable:
		// 20 chars lands inside "sit", so the preview stops after "dolor".
		expect(preview).toBe('lorem ipsum dolor…');
	});

	it('leaves a short body alone', () => {
		expect(entryPreview(entry({ body: 'short' }))).toBe('short');
	});

	it('leaves a body of exactly maxLength alone', () => {
		expect(entryPreview(entry({ body: 'abcde' }), 5)).toBe('abcde');
	});

	it('hard-cuts a single unbroken word', () => {
		// No space to cut on: better a clipped word than an overflowing card.
		expect(entryPreview(entry({ body: 'a'.repeat(50) }), 10)).toBe(`${'a'.repeat(10)}…`);
	});

	it('is empty for an empty body', () => {
		expect(entryPreview(entry({ body: '   ' }))).toBe('');
	});

	it('maxLength of 0 with an empty body stays empty', () => {
		// Hits the `collapsed.length <= maxLength` branch directly: 0 <= 0.
		expect(entryPreview(entry({ body: '' }), 0)).toBe('');
	});

	it('maxLength of 0 with a non-empty body collapses to just the ellipsis', () => {
		// Documents current behaviour rather than asserting it is ideal: `slice(0, 0)`
		// yields '', so a 0 cap on real text renders as a bare ellipsis, not an error.
		expect(entryPreview(entry({ body: 'short' }), 0)).toBe('…');
	});

	it('a negative maxLength reinterprets via Array.slice’s negative-index semantics', () => {
		// BUG (documented, not fixed here): `collapsed.slice(0, maxLength)` with a
		// negative maxLength does not mean "no limit" or "empty" — JS treats a negative
		// end as "up to length + maxLength", i.e. it trims characters off the *end* of
		// the body instead of capping the front. A caller passing a negative maxLength
		// by accident gets a plausible-looking but wrong preview instead of a guard.
		const body = 'hello world of memories';
		expect(entryPreview(entry({ body }), -5)).toBe('hello world of…');
	});

	it('can split a multibyte emoji surrogate pair at the cut, producing a lone surrogate', () => {
		// BUG (documented, not fixed here): entryPreview truncates on UTF-16 code units
		// via String.slice, not grapheme clusters. Landing the cut inside a surrogate
		// pair leaves an unpaired high surrogate in the output, which browsers render as
		// a broken/replacement glyph on the entry card.
		const body = 'abc' + '\u{1F600}'.repeat(10);
		const preview = entryPreview(entry({ body }), 4);
		const hasLoneHighSurrogate = /[\uD800-\uDBFF](?![\uDC00-\uDFFF])/.test(preview);
		expect(hasLoneHighSurrogate).toBe(true);
	});
});

describe('memoryDateSummary', () => {
	it('names an era in the writer’s own words', () => {
		expect(memoryDateSummary(entry({ occurred_precision: 'era', era_label: 'my childhood' }))).toBe(
			strings.memoryDate.summaryEra('my childhood')
		);
	});

	it('falls through to the unknown copy for an era with no label', () => {
		// Rather than rendering "around null" at a reader: an era nobody named says nothing.
		expect(memoryDateSummary(entry({ occurred_precision: 'era', era_label: null }))).toBe(
			strings.memoryDate.summaryUnknown
		);
	});

	describe('in a time zone west of UTC', () => {
		// The API sends `occurred_start` as a bare calendar date ("1998-06-20", a Pydantic `date`),
		// which `new Date()` reads as UTC midnight. Formatting that instant in local time shows the
		// day before anywhere west of Greenwich. Pin a US zone so the suite catches it even on a
		// UTC CI runner.
		let savedTz: string | undefined;
		beforeEach(() => {
			savedTz = process.env.TZ;
			process.env.TZ = 'America/Chicago';
		});
		afterEach(() => {
			if (savedTz === undefined) delete process.env.TZ;
			else process.env.TZ = savedTz;
		});

		it('shows an exact day as the calendar day the writer chose', () => {
			// Built from local parts, so it is 20 June wherever the suite runs: an expectation that
			// does not share the code under test's parsing.
			const twentiethOfJune = new Date(1998, 5, 20).toLocaleDateString();
			expect(
				memoryDateSummary(entry({ occurred_precision: 'exact', occurred_start: '1998-06-20' }))
			).toBe(strings.memoryDate.summaryExact(twentiethOfJune));
		});

		it('formats a calendar date in any style without shifting the day', () => {
			expect(calendarDateLabel('1998-06-20', { dateStyle: 'long' })).toBe(
				new Date(1998, 5, 20).toLocaleDateString(undefined, { dateStyle: 'long' })
			);
		});
	});

	it('formats a year', () => {
		expect(
			memoryDateSummary(
				entry({ occurred_precision: 'year', occurred_start: '1972-01-01T00:00:00Z' })
			)
		).toBe(strings.memoryDate.summaryYear(1972));
	});

	it('formats a range', () => {
		expect(
			memoryDateSummary(
				entry({
					occurred_precision: 'range',
					occurred_start: '1955-01-01T00:00:00Z',
					occurred_end: '1961-01-01T00:00:00Z'
				})
			)
		).toBe(strings.memoryDate.summaryRange(1955, 1961));
	});

	it('falls through when a range is missing its end', () => {
		expect(
			memoryDateSummary(
				entry({
					occurred_precision: 'range',
					occurred_start: '1955-01-01T00:00:00Z',
					occurred_end: null
				})
			)
		).toBe(strings.memoryDate.summaryUnknown);
	});

	it('falls through when a precision is set but no date was ever entered', () => {
		expect(memoryDateSummary(entry({ occurred_precision: 'year', occurred_start: null }))).toBe(
			strings.memoryDate.summaryUnknown
		);
	});

	it('is the unknown copy for an unknown precision', () => {
		expect(memoryDateSummary(entry({ occurred_precision: 'unknown' }))).toBe(
			strings.memoryDate.summaryUnknown
		);
	});

	it('reads a year in UTC, so a New Year’s Day memory keeps its year in every timezone', () => {
		// `getUTCFullYear` rather than `getFullYear`: 1 January 1972 UTC is still 1972 for a
		// reader in Los Angeles, where local time makes it 31 December 1971.
		expect(
			memoryDateSummary(
				entry({ occurred_precision: 'year', occurred_start: '1972-01-01T00:00:00Z' })
			)
		).toBe(strings.memoryDate.summaryYear(1972));
	});
});

describe('confirmationFor', () => {
	it('standing is the warm shared copy', () => {
		expect(confirmationFor(entry({ visibility: 'standing' }), null)).toBe(
			strings.publish.confirmShared
		);
	});

	it('private', () => {
		expect(confirmationFor(entry({ visibility: 'private' }), null)).toBe(
			strings.publish.confirmPrivate
		);
	});

	it('custom names the audience', () => {
		expect(confirmationFor(entry({ visibility: 'custom' }), 'Grandchildren')).toContain(
			'Grandchildren'
		);
	});

	it('custom without a name still reads as a sentence', () => {
		expect(confirmationFor(entry({ visibility: 'custom' }), null)).toBe(
			strings.publish.confirmCustom(strings.publish.chooseWhoCustom)
		);
	});

	it('custom with an empty-string name is not treated the same as null', () => {
		// BUG (documented, not fixed here): the `??` fallback only catches null/undefined,
		// not falsy strings. No current caller passes '', but the signature (`string | null`)
		// allows it, and the result reads as a broken sentence rather than falling back to
		// `chooseWhoCustom` the way `null` does.
		expect(confirmationFor(entry({ visibility: 'custom' }), '')).toBe(
			strings.publish.confirmCustom('')
		);
	});
});
