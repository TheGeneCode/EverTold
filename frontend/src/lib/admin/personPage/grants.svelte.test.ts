import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import PersonPage from '../../../routes/admin/people/[id]/+page.svelte';
import { ApiError } from '#lib/api/client.ts';
import {
	grantJournal,
	listPeople,
	listPersonGrants,
	revokeJournal,
	type PersonGrant
} from '#lib/api/admin.ts';
import { strings } from '#lib/strings.ts';
import { deferred, grant, person, resetPersonPageMocks } from './helpers';

vi.mock('$app/state', () => import('./mocks').then((m) => m.appState()));
vi.mock('$app/navigation', () => import('./mocks').then((m) => m.appNavigation()));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/admin/issued.svelte', () => import('./mocks').then((m) => m.issued()));
vi.mock('#lib/api/admin.ts', () => import('./mocks').then((m) => m.adminApi()));
vi.mock('#lib/api/adminEmail.ts', () => import('./mocks').then((m) => m.adminEmailApi()));

beforeEach(resetPersonPageMocks);

describe('journals they can read', () => {
	it('lists granted journals', async () => {
		vi.mocked(listPersonGrants).mockResolvedValue([
			grant({ journal_id: 'journal-2', journaler_display_name: 'Alan' }),
			grant({ journal_id: 'journal-3', journaler_display_name: 'Bea', journaler_person_id: 'p-3' })
		]);

		mount(PersonPage);

		const rows = await screen.findAllByTestId('grant-row');
		expect(rows).toHaveLength(2);
		expect(rows[0]).toHaveTextContent("Alan's journal");
		expect(rows[1]).toHaveTextContent("Bea's journal");
	});

	it('shows the empty line with no grants', async () => {
		vi.mocked(listPersonGrants).mockResolvedValue([]);

		mount(PersonPage);

		expect(await screen.findByTestId('grant-empty')).toBeInTheDocument();
		expect(screen.queryByTestId('grant-row')).not.toBeInTheDocument();
	});

	it('shows the revoke explanation before the button', async () => {
		vi.mocked(listPersonGrants).mockResolvedValue([grant()]);

		mount(PersonPage);

		const row = await screen.findByTestId('grant-row');
		expect(row).toHaveTextContent(
			"They'll stop seeing this journal straight away. Nothing anyone wrote is deleted, and you can give it back later."
		);
		expect(row.querySelector('[data-testid="grant-revoke"]')).not.toBeNull();
	});

	it('re-renders from the response after granting', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person(),
			person({ id: 'person-2', display_name: 'Alan', role: 'journaler', journal_id: 'journal-2' })
		]);
		vi.mocked(listPersonGrants).mockResolvedValue([]);
		vi.mocked(grantJournal).mockResolvedValue([
			grant({ journal_id: 'journal-2', journaler_display_name: 'Alan' }),
			grant({ journal_id: 'journal-3', journaler_display_name: 'Bea', journaler_person_id: 'p-3' })
		]);

		mount(PersonPage);

		const select = await screen.findByTestId<HTMLSelectElement>('grant-journal');
		await fireEvent.change(select, { target: { value: 'journal-2' } });
		await fireEvent.submit(await screen.findByTestId('grant-add-form'));

		expect(await screen.findAllByTestId('grant-row')).toHaveLength(2);
		expect(grantJournal).toHaveBeenCalledWith('person-1', 'journal-2');
	});

	it('re-renders from the response after revoking', async () => {
		vi.mocked(listPersonGrants).mockResolvedValue([
			grant({ journal_id: 'journal-2', journaler_display_name: 'Alan' }),
			grant({ journal_id: 'journal-3', journaler_display_name: 'Bea', journaler_person_id: 'p-3' })
		]);
		vi.mocked(revokeJournal).mockResolvedValue([
			grant({ journal_id: 'journal-3', journaler_display_name: 'Bea', journaler_person_id: 'p-3' })
		]);

		mount(PersonPage);

		const revokeButtons = await screen.findAllByTestId('grant-revoke');
		await fireEvent.click(revokeButtons[0]);

		await expect
			.poll(() => screen.findAllByTestId('grant-row').then((rows) => rows.length))
			.toBe(1);
		expect(revokeJournal).toHaveBeenCalledWith('person-1', 'journal-2');
	});

	it("surfaces the server's detail when a grant fails", async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person(),
			person({ id: 'person-2', display_name: 'Alan', role: 'journaler', journal_id: 'journal-2' })
		]);
		vi.mocked(listPersonGrants).mockResolvedValue([]);
		vi.mocked(grantJournal).mockRejectedValue(
			new ApiError(409, 'They already write this journal.')
		);

		mount(PersonPage);

		const select = await screen.findByTestId<HTMLSelectElement>('grant-journal');
		await fireEvent.change(select, { target: { value: 'journal-2' } });
		await fireEvent.submit(await screen.findByTestId('grant-add-form'));

		expect(await screen.findByTestId('admin-error')).toHaveTextContent(
			'They already write this journal.'
		);
		expect(screen.getByTestId('grant-empty')).toBeInTheDocument();
	});

	it('replaces the add form with an explanation when nothing is grantable', async () => {
		vi.mocked(listPeople).mockResolvedValue([person({ journal_id: 'journal-1' })]);
		vi.mocked(listPersonGrants).mockResolvedValue([]);

		mount(PersonPage);

		expect(await screen.findByTestId('grant-none-to-add')).toBeInTheDocument();
		expect(screen.queryByTestId('grant-journal')).not.toBeInTheDocument();
	});
});

/**
 * Gaps named in the phase 2 handoff: a failed revoke's effect on `revokingGrant`, and whether
 * `addGrant`/`removeGrant` guard against re-entry themselves or only rely on the markup's
 * `disabled={...}` (which a directly-dispatched event — the same `fireEvent.submit`/
 * `fireEvent.click` pattern the rest of this file already uses — does not respect).
 */
describe('grant/revoke re-entry and failure boundaries', () => {
	it('resets revokingGrant and re-enables the button after a failed revoke, surfacing the detail', async () => {
		vi.mocked(listPersonGrants).mockResolvedValue([
			grant({ journal_id: 'journal-2', journaler_display_name: 'Alan' })
		]);
		vi.mocked(revokeJournal).mockRejectedValue(new ApiError(404, 'Already gone.'));

		mount(PersonPage);
		const revokeButton = await screen.findByTestId<HTMLButtonElement>('grant-revoke');

		await fireEvent.click(revokeButton);

		expect(await screen.findByTestId('admin-error')).toHaveTextContent('Already gone.');
		// The finally block resets revokingGrant to '' regardless of outcome, so the button
		// must not be left permanently disabled after a failed revoke.
		expect(revokeButton.disabled).toBe(false);
		expect(revokeButton).toHaveTextContent('Take this away');
		// grants was never reassigned on failure, so the row is still there.
		expect(await screen.findAllByTestId('grant-row')).toHaveLength(1);
	});

	it('a network-style (non-ApiError) revoke failure also resets revokingGrant and shows the generic error', async () => {
		vi.mocked(listPersonGrants).mockResolvedValue([
			grant({ journal_id: 'journal-2', journaler_display_name: 'Alan' })
		]);
		vi.mocked(revokeJournal).mockRejectedValue(new TypeError('Failed to fetch'));

		mount(PersonPage);
		const revokeButton = await screen.findByTestId<HTMLButtonElement>('grant-revoke');

		await fireEvent.click(revokeButton);

		expect(await screen.findByTestId('admin-error')).toHaveTextContent(strings.errors.generic);
		expect(revokeButton.disabled).toBe(false);
	});

	it('ignores a second submit while a grant is still in flight', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person(),
			person({ id: 'person-2', display_name: 'Alan', role: 'journaler', journal_id: 'journal-2' })
		]);
		vi.mocked(listPersonGrants).mockResolvedValue([]);
		const pending = deferred<PersonGrant[]>();
		vi.mocked(grantJournal).mockReturnValue(pending.promise);

		mount(PersonPage);
		const select = await screen.findByTestId<HTMLSelectElement>('grant-journal');
		await fireEvent.change(select, { target: { value: 'journal-2' } });
		const form = await screen.findByTestId('grant-add-form');

		// Two submits dispatched back-to-back while the first is still in flight — the same
		// window a double-tap opens, since `disabled={granting}` only ever prevents a second
		// *browser-initiated* submit via that same button, not a second dispatch of the
		// `submit` event itself. The handler's own `granting` guard is what has to catch this.
		const first = fireEvent.submit(form);
		const second = fireEvent.submit(form);
		await Promise.all([first, second]);
		pending.resolve([]);
		await pending.promise;

		expect(grantJournal).toHaveBeenCalledTimes(1);
	});

	it('ignores a second click while a revoke is still in flight', async () => {
		vi.mocked(listPersonGrants).mockResolvedValue([
			grant({ journal_id: 'journal-2', journaler_display_name: 'Alan' })
		]);
		const pending = deferred<PersonGrant[]>();
		vi.mocked(revokeJournal).mockReturnValue(pending.promise);

		mount(PersonPage);
		const revokeButton = await screen.findByTestId('grant-revoke');

		const first = fireEvent.click(revokeButton);
		const second = fireEvent.click(revokeButton);
		await Promise.all([first, second]);
		pending.resolve([]);
		await pending.promise;

		expect(revokeJournal).toHaveBeenCalledTimes(1);
	});
});
