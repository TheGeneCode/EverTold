import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import PersonPage from '../../../routes/admin/people/[id]/+page.svelte';
import { giveJournal, listPeople, qrUrl } from '#lib/api/admin.ts';
import { strings } from '#lib/strings.ts';
import { issuedLink, person, resetPersonPageMocks } from './helpers';

vi.mock('$app/state', () => import('./mocks').then((m) => m.appState()));
vi.mock('$app/navigation', () => import('./mocks').then((m) => m.appNavigation()));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/admin/issued.svelte', () => import('./mocks').then((m) => m.issued()));
vi.mock('#lib/api/admin.ts', () => import('./mocks').then((m) => m.adminApi()));
vi.mock('#lib/api/adminEmail.ts', () => import('./mocks').then((m) => m.adminEmailApi()));

beforeEach(resetPersonPageMocks);

/**
 * "A journal of their own" is reached by three different people, and until this phase it said
 * the Steward's sentence to all of them and always showed a claim link afterwards — including
 * for somebody already signed in on their own phone, for whom that link is a live credential
 * with no job. `promotion.test.ts` covers the sentence-picking in isolation; these pin that the
 * page actually wires it up, and that a linkless promotion still confirms itself on screen
 * rather than going silent.
 */
describe('a journal of their own', () => {
	it('the promotion section names the reader, not the Steward', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person({ role: 'viewer', roles: ['viewer'], journal_id: null, journals: [] })
		]);

		mount(PersonPage);

		expect(await screen.findByTestId('give-journal-explain')).toHaveTextContent(
			strings.admin.giveJournalExplainReader('Grandma')
		);
	});

	it('promoting somebody with a device shows a confirmation, not a link', async () => {
		const promoted = person({ journal_id: 'journal-1' });
		vi.mocked(giveJournal).mockResolvedValue({ person: promoted, link: null });

		mount(PersonPage);
		await fireEvent.click(await screen.findByTestId('person-give-journal'));

		expect(giveJournal).toHaveBeenCalledWith('person-1');
		expect(await screen.findByTestId('give-journal-done')).toHaveTextContent(
			strings.admin.giveJournalDone('Grandma')
		);
		// The whole point of the null link: nothing to send, so nothing to show. A link field
		// here would be a live credential the Steward never needed to hand over.
		expect(screen.queryAllByTestId('link-url')).toHaveLength(0);
	});

	it('promoting somebody with no device still shows the link', async () => {
		const promoted = person({ journal_id: 'journal-1' });
		vi.mocked(giveJournal).mockResolvedValue({ person: promoted, link: issuedLink() });
		vi.mocked(qrUrl).mockResolvedValue('data:image/png;base64,');

		mount(PersonPage);
		await fireEvent.click(await screen.findByTestId('person-give-journal'));

		expect(await screen.findByTestId('link-url')).toHaveValue(issuedLink().url);
		expect(screen.queryAllByTestId('give-journal-done')).toHaveLength(0);
	});
});
