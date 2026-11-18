import { fireEvent, render as mount, screen, waitFor } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import WritePage from '../../routes/(journaler)/write/+page.svelte';
import { db } from '#lib/sync/db.ts';
import { listEntries } from '#lib/sync/entries.ts';
import { putEntry, putPrompt } from '#lib/sync/mirror.ts';
import { rememberAuth } from '#lib/sync/session.ts';
import { makeEntry, makePrompt } from '#lib/sync/test-helpers.ts';

/**
 * `/write` used to always seed a blank composer. Now it resumes the newest unfinished story
 * from the mirror first — these tests exercise the precedence rules and the "don't show me
 * this again" preference against a mounted page, since `resumeDraft.test.ts` only covers the
 * pure selection logic in isolation.
 */

vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
vi.mock('#lib/sync/entries.ts', async (importOriginal) => {
	const actual = await importOriginal<typeof import('#lib/sync/entries.ts')>();
	return { ...actual, listEntries: vi.fn(actual.listEntries) };
});

// `$state` (not a plain mutable object) so that calling `goto()` *after* a component is already
// mounted actually re-triggers its `$derived`/`$effect` reads of `page.url`, the way SvelteKit's
// real `$app/state` does on an in-app navigation. Every existing test in this file only calls
// `goto()` before `mount()`, so this is a strict widening — it changes nothing for them, but it
// makes an in-place-navigation race reachable at all (see "in-flight listEntries" below).
const url = $state({ current: new URL('http://localhost/write') });
vi.mock('$app/state', () => ({
	page: {
		get url() {
			return url.current;
		}
	}
}));

const JOURNAL = 'journal-1';

function goto(path: string): void {
	url.current = new URL(`http://localhost${path}`);
}

async function seedJournaler(): Promise<void> {
	await rememberAuth(db, {
		status: { setup_complete: true, signed_in: true },
		person_id: 'mary',
		journal_id: JOURNAL,
		is_steward: false,
		display_name: 'Mary',
		has_grants: false,
		default_surface: null
	});
}

/** A `localStorage` a test can actually inspect, matching `prefs.test.ts`'s stub shape. */
function fakeStorage(): Storage {
	const store = new Map<string, string>();
	return {
		getItem: (key: string) => store.get(key) ?? null,
		setItem: (key: string, value: string) => void store.set(key, value),
		removeItem: (key: string) => void store.delete(key),
		clear: () => store.clear(),
		key: () => null,
		get length() {
			return store.size;
		}
	} as Storage;
}

describe('the write screen', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		goto('/write');
		vi.stubGlobal('localStorage', fakeStorage());
		await db.entries.clear();
		await db.outbox.clear();
		await db.prompts.clear();
		await db.meta.clear();
		await seedJournaler();
	});

	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it('resumes the draft into the editor', async () => {
		await putEntry(
			db,
			makeEntry({ id: 'e1', journal_id: JOURNAL, status: 'draft', body: 'The orchard' })
		);

		mount(WritePage);

		expect(await screen.findByTestId('entry-body')).toHaveValue('The orchard');
		expect(screen.getByTestId('resume-draft-notice')).toBeInTheDocument();
	});

	it('opens blank when there is no draft', async () => {
		mount(WritePage);

		expect(await screen.findByTestId('entry-body')).toHaveValue('');
		expect(screen.queryByTestId('resume-draft-notice')).toBeNull();
		expect(screen.queryByTestId('resume-draft-new')).toBeNull();
	});

	it('?new=1 opens blank even with a draft present', async () => {
		await putEntry(
			db,
			makeEntry({ id: 'e1', journal_id: JOURNAL, status: 'draft', body: 'The orchard' })
		);
		goto('/write?new=1');

		mount(WritePage);

		expect(await screen.findByTestId('entry-body')).toHaveValue('');
		expect(screen.queryByTestId('resume-draft-notice')).toBeNull();
	});

	it('?prompt= opens blank when the newest draft answers nothing', async () => {
		await putEntry(
			db,
			makeEntry({
				id: 'e1',
				journal_id: JOURNAL,
				status: 'draft',
				body: 'The orchard',
				answered_prompt_id: null
			})
		);
		goto('/write?prompt=q1');

		mount(WritePage);

		expect(await screen.findByTestId('entry-body')).toHaveValue('');
		expect(screen.queryByTestId('resume-draft-notice')).toBeNull();
	});

	it('?prompt= resumes the answer already started for that question', async () => {
		await putEntry(
			db,
			makeEntry({
				id: 'e1',
				journal_id: JOURNAL,
				status: 'draft',
				body: 'Grandma taught me',
				answered_prompt_id: 'q1'
			})
		);
		await putPrompt(
			db,
			makePrompt({ id: 'q1', journal_id: JOURNAL, rendered_text: 'What did she teach you?' })
		);
		goto('/write?prompt=q1');

		mount(WritePage);

		expect(await screen.findByTestId('entry-body')).toHaveValue('Grandma taught me');
		expect(screen.getByTestId('resume-draft-notice')).toBeInTheDocument();
		expect(screen.getByTestId('prompt-context')).toHaveTextContent('What did she teach you?');
	});

	it('a resumed answer with no query param still shows the question that was asked', async () => {
		await putEntry(
			db,
			makeEntry({
				id: 'e1',
				journal_id: JOURNAL,
				status: 'draft',
				body: 'Grandma taught me',
				answered_prompt_id: 'q1'
			})
		);
		await putPrompt(
			db,
			makePrompt({ id: 'q1', journal_id: JOURNAL, rendered_text: 'What did she teach you?' })
		);

		mount(WritePage);

		expect(await screen.findByTestId('prompt-context')).toHaveTextContent(
			'What did she teach you?'
		);
	});

	it('dismissing the banner hides it but leaves the words', async () => {
		await putEntry(
			db,
			makeEntry({ id: 'e1', journal_id: JOURNAL, status: 'draft', body: 'The orchard' })
		);

		mount(WritePage);
		await screen.findByTestId('resume-draft-notice');

		await fireEvent.click(screen.getByTestId('resume-draft-dismiss'));

		expect(screen.queryByTestId('resume-draft-notice')).toBeNull();
		expect(screen.getByTestId('entry-body')).toHaveValue('The orchard');
	});

	it('the "start a new story" link stays reachable after the banner is ticked away', async () => {
		await putEntry(
			db,
			makeEntry({ id: 'e1', journal_id: JOURNAL, status: 'draft', body: 'The orchard' })
		);

		mount(WritePage);
		await screen.findByTestId('resume-draft-notice');

		await fireEvent.click(screen.getByTestId('resume-draft-never'));

		await waitFor(() => expect(screen.queryByTestId('resume-draft-notice')).toBeNull());
		// The whole point of relocating this link out of the banner: ticking "never show this
		// again" must not also take away the only way back to a blank page.
		expect(screen.getByTestId('resume-draft-new')).toBeInTheDocument();
		expect(screen.getByTestId('resume-draft-new')).toHaveAttribute('href', '/write?new=1');
	});

	it('the tick persists and suppresses the banner on the next visit, but keeps the link', async () => {
		await putEntry(
			db,
			makeEntry({ id: 'e1', journal_id: JOURNAL, status: 'draft', body: 'The orchard' })
		);

		const first = mount(WritePage);
		await screen.findByTestId('resume-draft-notice');
		await fireEvent.click(screen.getByTestId('resume-draft-never'));
		await waitFor(() => expect(screen.queryByTestId('resume-draft-notice')).toBeNull());
		first.unmount();

		mount(WritePage);

		expect(await screen.findByTestId('entry-body')).toHaveValue('The orchard');
		expect(screen.queryByTestId('resume-draft-notice')).toBeNull();
		expect(screen.getByTestId('resume-draft-new')).toBeInTheDocument();
	});

	it('a throwing localStorage still shows the banner — the fail-safe direction is explaining too often', async () => {
		vi.stubGlobal('localStorage', {
			getItem: () => {
				throw new Error('site data blocked');
			},
			setItem: () => {}
		});
		await putEntry(
			db,
			makeEntry({ id: 'e1', journal_id: JOURNAL, status: 'draft', body: 'The orchard' })
		);

		mount(WritePage);

		expect(await screen.findByTestId('resume-draft-notice')).toBeInTheDocument();
	});

	it('a mirror read that rejects falls back to a blank page, not an error', async () => {
		vi.mocked(listEntries).mockRejectedValueOnce(new Error('indexeddb blocked'));
		await putEntry(
			db,
			makeEntry({ id: 'e1', journal_id: JOURNAL, status: 'draft', body: 'The orchard' })
		);

		mount(WritePage);

		expect(await screen.findByTestId('entry-editor')).toBeInTheDocument();
		expect(screen.getByTestId('entry-body')).toHaveValue('');
		expect(screen.queryByTestId('write-error')).toBeNull();
	});

	it('a stale in-flight mirror read cannot resurrect the old draft after "start new" already resolved blank', async () => {
		// Regression test for a race QA found: the $effect that decides `resumed` used to have no
		// cancellation guard for a superseded run. Sequence: journalId resolves, the FIRST
		// listEntries() call goes out and is held open; the writer navigates to ?new=1 before it
		// answers (a real in-app navigation, not a remount — SvelteKit reuses this component
		// instance for a query-only change) which synchronously commits a blank page; only THEN
		// does the stale read land, carrying the old draft. The effect's cleanup function now
		// flips a `current` flag to false on every re-run, and the stale read's `.then()` checks it
		// before touching state — so the blank page holds no matter when the stale read lands.
		await putEntry(
			db,
			makeEntry({ id: 'e1', journal_id: JOURNAL, status: 'draft', body: 'The orchard' })
		);

		let resolveStaleRead!: (entries: Awaited<ReturnType<typeof listEntries>>) => void;
		const staleRead = new Promise<Awaited<ReturnType<typeof listEntries>>>((resolve) => {
			resolveStaleRead = resolve;
		});
		vi.mocked(listEntries).mockImplementationOnce(() => staleRead);

		mount(WritePage);
		// Wait for journalId to resolve and the (held-open) listEntries() call to actually go out
		// — not just for "write-loading" to render, which is also true before journalId resolves
		// and would let this navigate away before the read is even in flight.
		await waitFor(() => expect(vi.mocked(listEntries)).toHaveBeenCalledTimes(1));

		// The writer doesn't wait: they tap "Start a new story instead" before the mirror answers.
		goto('/write?new=1');
		await waitFor(() => expect(screen.getByTestId('entry-body')).toHaveValue(''));
		expect(screen.queryByTestId('resume-draft-notice')).toBeNull();

		// Now the stale read for the original /write visit finally comes back, carrying the old
		// draft, well after the blank page committed.
		resolveStaleRead([
			{
				...makeEntry({ id: 'e1', journal_id: JOURNAL, status: 'draft', body: 'The orchard' }),
				is_deleted: 0,
				is_conflict: 0
			}
		]);

		// The blank page holds: the stale read is a no-op against a superseded run.
		await waitFor(() => expect(screen.getByTestId('entry-body')).toHaveValue(''));
		expect(screen.queryByTestId('resume-draft-notice')).toBeNull();
	});
});
