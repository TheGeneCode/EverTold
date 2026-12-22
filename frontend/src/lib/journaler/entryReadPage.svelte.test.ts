import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import EntryPage from '../../routes/(journaler)/entries/[id]/+page.svelte';
import { downloadArchive, entryExportUrl } from '#lib/api/export.ts';
import { db } from '#lib/sync/db.ts';
import { putEntry, putJournals, putReaction } from '#lib/sync/mirror.ts';
import { rememberAuth } from '#lib/sync/session.ts';
import { makeEntry, makeJournal, makeReaction } from '#lib/sync/test-helpers.ts';
import { strings } from '#lib/strings.ts';

vi.mock('$app/state', () => ({
	page: { params: { id: 'entry-1' }, url: new URL('http://localhost/entries/entry-1') }
}));
vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
vi.mock('#lib/api/export.ts', async (importOriginal) => {
	const actual = await importOriginal<typeof import('#lib/api/export.ts')>();
	return { ...actual, downloadArchive: vi.fn(() => Promise.resolve()) };
});

describe('the Journaler entry page wiring', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.entries.clear();
		await db.reactions.clear();
		await db.journals.clear();
		await db.meta.clear();
	});

	it("passes the writer's label and badge, keeps its content in order, and exports this entry", async () => {
		await putEntry(
			db,
			makeEntry({ id: 'entry-1', answered_prompt_text: 'Where did you grow up?' })
		);
		await putReaction(db, makeReaction({ entry_id: 'entry-1' }));

		mount(EntryPage);

		const reactions = await screen.findByTestId('entry-reactions');
		const article = screen.getByTestId('entry-read');
		expect(article).toHaveTextContent(strings.prompts.answeringHeading);
		expect(screen.getByTestId('badge-draft')).toBeInTheDocument();

		const ordered = [
			screen.getByTestId('entry-body-read'),
			reactions,
			screen.getByTestId('entry-edit-link'),
			screen.getByTestId('entry-print'),
			screen.getByTestId('entry-trash')
		];
		ordered.forEach((node, index) => {
			expect(article.contains(node)).toBe(true);
			if (index === 0) return;
			expect(
				ordered[index - 1].compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING
			).toBeTruthy();
		});

		await fireEvent.click(screen.getByTestId('entry-export'));
		expect(downloadArchive).toHaveBeenCalledWith(entryExportUrl('entry-1'), 'memory.zip');
	});

	describe('linked tellings (anchoring: only once published)', () => {
		async function seedGroup(status: 'draft' | 'published'): Promise<void> {
			await rememberAuth(db, {
				status: { setup_complete: true, signed_in: true },
				person_id: 'mary',
				journal_id: 'journal-1',
				is_steward: false,
				display_name: 'Mary',
				has_grants: false,
				default_surface: null
			});
			await putJournals(db, [
				makeJournal({ id: 'journal-1', journaler_person_id: 'mary' }),
				makeJournal({
					id: 'journal-2',
					journaler_person_id: 'ruth',
					journaler_display_name: 'Ruth'
				})
			]);
			await putEntry(db, makeEntry({ id: 'entry-1', status, telling_group_id: 'g' }));
			await putEntry(
				db,
				makeEntry({
					id: 'entry-2',
					journal_id: 'journal-2',
					status: 'published',
					telling_group_id: 'g'
				})
			);
		}

		it('hides tellings while the entry is a draft', async () => {
			await seedGroup('draft');
			mount(EntryPage);
			await screen.findByTestId('entry-read');
			await new Promise((resolve) => setTimeout(resolve, 50));
			expect(screen.queryByTestId('other-tellings')).toBeNull();
		});

		it('shows tellings once published', async () => {
			await seedGroup('published');
			mount(EntryPage);
			expect(await screen.findByTestId('other-tellings')).toBeInTheDocument();
		});
	});
});
