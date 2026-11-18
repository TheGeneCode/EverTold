import { fireEvent, screen } from '@testing-library/svelte';
import { vi } from 'vitest';
import { listAsks, type Ask } from '#lib/api/asks.ts';
import { db } from '#lib/sync/db.ts';
import { cachedJournals } from '#lib/sync/journals.ts';
import { myAsks, putJournals, putPrompt } from '#lib/sync/mirror.ts';
import { rememberAuth } from '#lib/sync/session.ts';
import { makeJournal, makePrompt } from '#lib/sync/test-helpers.ts';

/**
 * Fixtures, seeds and resets shared by the `askPage/*.svelte.test.ts` specs. Every spec mocks
 * the modules imported above (see `./mocks.ts`), so the spied ones here are those mocks.
 */

export const VIEWER = 'viewer-person';
export const MARY = makeJournal({
	id: 'j-mary',
	journaler_person_id: 'mary',
	journaler_display_name: 'Mary'
});
export const ALAN = makeJournal({
	id: 'j-alan',
	journaler_person_id: 'alan',
	journaler_display_name: 'Alan'
});

export function ask(overrides: Partial<Ask> = {}): Ask {
	return {
		id: 'p-1',
		journal_id: 'j-mary',
		journal_title: "Mary's journal",
		journaler_display_name: 'Mary',
		rendered_text: 'How did you two meet?',
		source: 'custom',
		state: 'pile',
		about_entry_id: null,
		answered: false,
		answer_entry_id: null,
		answer_entry_title: null,
		created_at: '2026-01-01T00:00:00Z',
		...overrides
	};
}

export function asksPage(items: Ask[]): {
	items: Ask[];
	has_more: boolean;
	next_offset: number | null;
} {
	return { items, has_more: false, next_offset: null };
}

export async function setUrl(search = ''): Promise<void> {
	// Cast past the ambient `$app/state` type: the real `page.url.pathname` is a literal union
	// of known routes, but this module is mocked (each spec's `vi.mock('$app/state', ...)`), so
	// the object here is really the plain mutable stub the mock returns.
	const mod = (await import('$app/state')) as unknown as { page: { url: URL } };
	mod.page.url = new URL(`http://localhost/ask${search}`);
}

export async function seedViewer(): Promise<void> {
	await rememberAuth(db, {
		status: { setup_complete: true, signed_in: true },
		person_id: VIEWER,
		journal_id: null,
		is_steward: false,
		display_name: 'Ruth',
		has_grants: true,
		default_surface: null
	});
}

export async function seedAsked(overrides: Parameters<typeof makePrompt>[0] = {}): Promise<void> {
	await putPrompt(
		db,
		makePrompt({
			id: 'p-1',
			journal_id: 'j-mary',
			source: 'custom',
			author_person_id: VIEWER,
			author_display_name: 'Ruth',
			rendered_text: 'How did you two meet?',
			...overrides
		})
	);
}

export async function typeQuestion(value: string): Promise<void> {
	await fireEvent.input(await screen.findByTestId('ask-composer-text'), { target: { value } });
}

/** What every describe resets: mocks at their defaults, an empty mirror and storage. */
export async function resetAskPage(): Promise<void> {
	vi.clearAllMocks();
	vi.mocked(listAsks).mockRejectedValue(new Error('offline'));
	vi.mocked(cachedJournals).mockImplementation(
		(await vi.importActual<typeof import('#lib/sync/journals.ts')>('#lib/sync/journals.ts'))
			.cachedJournals
	);
	await db.entries.clear();
	await db.journals.clear();
	await db.prompts.clear();
	await db.outbox.clear();
	await db.meta.clear();
	localStorage.clear();
}

/** The reset for the reader's own asked list: signed in, Mary's journal here, `myAsks` real. */
export async function resetAskedList(): Promise<void> {
	await resetAskPage();
	vi.mocked(myAsks).mockImplementation(
		(await vi.importActual<typeof import('#lib/sync/mirror.ts')>('#lib/sync/mirror.ts')).myAsks
	);
	await setUrl();
	await seedViewer();
	await putJournals(db, [MARY]);
}
