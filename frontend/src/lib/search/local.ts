/**
 * Searching this device's mirror.
 *
 * Makes **no visibility decision.** The mirror holds exactly what `visible_entry_filter` let
 * through on the last pull, so a client-side permission check would be a second copy of a
 * predicate that deliberately exists in one place on the server — the same reason there is no
 * `/feed` endpoint. What this does apply are the two product rules the server applies for the
 * same reasons: trash out (a memory you put away is not offered back), drafts in (an
 * unfinished story is exactly what its writer is hunting for).
 */
import { cachedJournals } from '#lib/sync/journals.ts';
import { listAllEntries } from '#lib/sync/entries.ts';
import type { MirrorEntry, MirrorJournal } from '#lib/sync/db.ts';
import { makeSnippet, markAll, stripMarkup, terms } from '#lib/search/highlight.ts';
import { rank, type Candidate } from '#lib/search/ranking.ts';
import {
	EMPTY_RESULT,
	type SearchGroup,
	type SearchHit,
	type SearchResult
} from '#lib/search/types.ts';

/**
 * How many entries one device search may return. The server's `MAX_HITS`, restated rather
 * than imported — the two caps mean the same thing and must move together, and the number is
 * what makes "showing the first 50" true of either source.
 */
export const MAX_HITS = 50;

export function searchMirror(
	entries: readonly MirrorEntry[],
	journals: readonly MirrorJournal[],
	query: string
): SearchResult {
	// Stripped before anything is compared, exactly where `service.search` strips it: the phrase
	// LIKE below is this file's `_literal_pass`, and hunting the literal string `<b>blah</b>`
	// while the terms had moved on to the word is the disagreement that split the two sources.
	const searched = stripMarkup(query).trim();
	const searchTerms = terms(searched);
	if (searchTerms.length === 0) return EMPTY_RESULT;

	const phrase = searched.toLowerCase();
	// The whole typed phrase first, so "Ruth Ellen" marks as one span rather than two adjacent
	// ones with a gap between them — the same ordering `service._build_hit` uses.
	const highlightTerms = unique([phrase, ...searchTerms]);
	const byJournal = new Map(journals.map((journal) => [journal.id, journal]));

	const candidates: Candidate[] = [];
	const matched = new Map<string, MirrorEntry>();
	for (const entry of entries) {
		// An entry whose journal is not cached is dropped rather than grouped nameless, the same
		// call `feedItems` makes and for the same reason: a heading with no name tells a reader
		// nothing, and the boot path refreshes the cache anyway.
		if (entry.is_deleted === 1 || !byJournal.has(entry.journal_id)) continue;

		const title = entry.title ?? '';
		const titleHit = contains(title, phrase, searchTerms);
		// Spoken words and photo captions rank as body words (the server's attachment-text pass
		// does the same), and are matched whatever the Steward switches say: words that exist
		// stay findable.
		const transcript = attachmentText(entry);
		const bodyHit =
			contains(entry.body, phrase, searchTerms) ||
			(transcript !== '' && contains(transcript, phrase, searchTerms));
		// Candidacy is judged on the two fields together, because a query whose words are split
		// across the title and the body ("wedding" / "cake") is one the server's FTS pass finds.
		if (!titleHit && !bodyHit && !contains(`${title} ${entry.body}`, phrase, searchTerms)) {
			continue;
		}

		matched.set(entry.id, entry);
		candidates.push({
			entry_id: entry.id,
			journal_id: entry.journal_id,
			title_hit: titleHit,
			name_hit: false,
			body_hit: bodyHit,
			// The mirror has no bm25 to offer; see the `Candidate` docstring.
			fts_score: null,
			created_at: entry.created_at
		});
	}

	const ranked = rank(candidates);
	const kept = ranked.slice(0, MAX_HITS);

	const grouped = new Map<string, SearchHit[]>();
	for (const candidate of kept) {
		const entry = matched.get(candidate.entry_id) as MirrorEntry;
		const hits = grouped.get(entry.journal_id);
		const hit = buildHit(entry, highlightTerms);
		if (hits === undefined) grouped.set(entry.journal_id, [hit]);
		else hits.push(hit);
	}

	// Insertion order is rank order — the first journal is the one holding the strongest hit,
	// because that hit is what created its bucket.
	const groups: SearchGroup[] = [...grouped].map(([journalId, hits]) => {
		const journal = byJournal.get(journalId) as MirrorJournal;
		return {
			journal_id: journalId,
			journal_title: journal.title,
			journaler_display_name: journal.journaler_display_name,
			hits
		};
	});

	// `searched`, not `query`: the field means what was looked for, and the screen names it.
	return { query: searched, source: 'device', groups, truncated: ranked.length > MAX_HITS };
}

/** Read the mirror and search it. The device-side half of `runSearch`. */
export async function searchThisDevice(query: string): Promise<SearchResult> {
	const [entries, journals] = await Promise.all([listAllEntries(), cachedJournals()]);
	return searchMirror(entries, journals, query);
}

/** One result card's worth of evidence. No `matched_names`: the device seeds no life facts. */
function buildHit(entry: MirrorEntry, highlightTerms: readonly string[]): SearchHit {
	return {
		entry_id: entry.id,
		journal_id: entry.journal_id,
		title: entry.title,
		title_marks: markAll(entry.title ?? '', highlightTerms),
		snippet: snippetFor(entry, highlightTerms),
		// Life facts *are* mirrored, but a device-side name pass is scope this phase does not
		// need: a device result is already flagged as the lesser of the two sources, and an
		// empty list renders as an ordinary text match rather than as missing information.
		matched_names: [],
		status: entry.status,
		occurred_precision: entry.occurred_precision,
		occurred_start: entry.occurred_start,
		occurred_end: entry.occurred_end,
		era_label: entry.era_label,
		created_at: entry.created_at
	};
}

/**
 * Every attachment's transcript (audio) and caption (any kind), non-empty, in position order,
 * joined. Legacy mirror rows may lack `attachments`.
 */
function attachmentText(entry: MirrorEntry): string {
	return [...(entry.attachments ?? [])]
		.sort((a, b) => (a.position ?? 0) - (b.position ?? 0))
		.flatMap((a) => [a.transcript, a.caption])
		.filter((text): text is string => typeof text === 'string' && text !== '')
		.join('\n');
}

/** The body's snippet, unless the body has no mark and the spoken words or a caption do. */
function snippetFor(entry: MirrorEntry, highlightTerms: readonly string[]) {
	const fromBody = makeSnippet(entry.body, highlightTerms);
	if (fromBody.marks.length > 0) return fromBody;
	const transcript = attachmentText(entry);
	if (transcript === '') return fromBody;
	const fromTranscript = makeSnippet(transcript, highlightTerms);
	return fromTranscript.marks.length > 0 ? fromTranscript : fromBody;
}

/** The phrase somebody typed, or every word of it, present in `text`. Case-insensitive. */
function contains(text: string, phrase: string, searchTerms: readonly string[]): boolean {
	const haystack = text.toLowerCase();
	if (phrase !== '' && haystack.includes(phrase)) return true;
	return searchTerms.every((term) => haystack.includes(term));
}

/** Order-preserving de-duplication, dropping empties. The port of `service._unique`. */
function unique(values: readonly string[]): string[] {
	const seen = new Set<string>();
	const kept: string[] = [];
	for (const value of values) {
		const folded = value.toLowerCase();
		if (folded === '' || seen.has(folded)) continue;
		seen.add(folded);
		kept.push(value);
	}
	return kept;
}
