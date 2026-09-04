import { fireEvent, render as mount, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import PersonPage from '../../routes/admin/people/[id]/+page.svelte';
import { goto } from '$app/navigation';
import { ApiError } from '$lib/api/client';
import {
	fetchRemovalImpact,
	giveJournal,
	grantJournal,
	listDevices,
	listLinks,
	listPeople,
	listPersonGrants,
	qrUrl,
	removePerson,
	renameDevice,
	restorePerson,
	revokeDevice,
	revokeJournal,
	setDefaultSurface,
	type AdminDevice,
	type AdminPerson,
	type IssuedLink,
	type PersonGrant
} from '$lib/api/admin';
import { patchPersonContact } from '$lib/api/adminEmail';
import { takeIssued } from '$lib/admin/issued.svelte';
import { strings } from '$lib/strings';

/**
 * Risk area 3 from the phase 6 handoff: the contact block's autosave (`saveContactEmail`,
 * `toggleNotify` in `routes/admin/people/[id]/+page.svelte`) has no debounce and — the part
 * this file exists to pin — no rollback when `patchPersonContact` rejects. Both handlers only
 * reassign `person` on success; on failure they set the page-level `error` string and leave
 * `person` exactly as it was. Because the inputs are one-way (`checked={person.nudge}`,
 * `value={person.email ?? ''}`, not `bind:`), the DOM keeps whatever the user just typed or
 * clicked — it does not "spring back" to the server value on its own. So a failed save is a
 * *silent* desync: the control visibly shows the user's edit, the server still holds the old
 * value, and the only signal anything went wrong is the generic banner at the top of the page.
 */

vi.mock('$app/state', () => ({ page: { params: { id: 'person-1' } } }));
vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/paths', () => ({ resolve: (path: string) => path }));
vi.mock('$lib/admin/issued.svelte', () => ({ takeIssued: vi.fn() }));
vi.mock('$lib/api/admin', () => ({
	listPeople: vi.fn(),
	listLinks: vi.fn(),
	listDevices: vi.fn(),
	listPersonGrants: vi.fn(),
	fetchRemovalImpact: vi.fn(),
	removePerson: vi.fn(),
	restorePerson: vi.fn(),
	grantJournal: vi.fn(),
	giveJournal: vi.fn(),
	revokeJournal: vi.fn(),
	issueLink: vi.fn(),
	qrUrl: vi.fn(),
	revokeDevice: vi.fn(),
	renameDevice: vi.fn(),
	setDefaultSurface: vi.fn()
}));
vi.mock('$lib/api/adminEmail', () => ({
	sendLinkByEmail: vi.fn(),
	patchPersonContact: vi.fn()
}));

function issuedLink(overrides: Partial<IssuedLink> = {}): IssuedLink {
	return {
		id: 'link-1',
		purpose: 'claim',
		url: 'https://example.com/join/abc123',
		expires_at: '2026-08-21T00:00:00Z',
		...overrides
	};
}

function person(overrides: Partial<AdminPerson> = {}): AdminPerson {
	const role = overrides.role ?? 'journaler';
	const journalId = overrides.journal_id === undefined ? null : overrides.journal_id;
	// `journals` defaults from `role`/`journal_id` when not given explicitly, so a fixture built
	// the old way — naming only `role` and `journal_id` — still produces a person `writtenJournalId`
	// recognises as a writer, the same way `admin/grants.test.ts`'s fixture does.
	const displayName = overrides.display_name ?? 'Grandma';
	const journals =
		overrides.journals ??
		(role === 'journaler' && journalId
			? [
					{
						journal_id: journalId,
						journal_title: `${displayName}'s journal`,
						journaler_display_name: displayName,
						relation: 'writes' as const,
						retired: false
					}
				]
			: []);
	return {
		id: 'person-1',
		display_name: displayName,
		is_steward: false,
		email: 'grandma@example.com',
		roles: [role],
		role,
		journal_id: journalId,
		device_count: 0,
		latest_link_state: null,
		nudge: true,
		digest: true,
		answered: true,
		asked: true,
		journals,
		default_surface: null,
		removed_at: null,
		...overrides
	};
}

function impact(overrides: Partial<import('$lib/api/admin').RemovalImpact> = {}) {
	return {
		person_id: 'person-1',
		display_name: 'Grandma',
		writes_journal_id: null,
		writes_journal_title: null,
		entry_count: 0,
		reader_count: 0,
		reads_count: 0,
		device_count: 0,
		blocked: null as 'last_steward' | 'self' | null,
		...overrides
	};
}

function device(overrides: Partial<AdminDevice> = {}): AdminDevice {
	return {
		id: 'd1',
		label: 'iPhone',
		created_at: '2026-07-01T00:00:00Z',
		last_seen_at: '2026-07-19T10:00:00Z',
		revoked_at: null,
		is_current: false,
		...overrides
	};
}

function grant(overrides: Partial<PersonGrant> = {}): PersonGrant {
	return {
		journal_id: 'journal-2',
		journal_title: "Someone else's journal",
		journaler_display_name: 'Alan',
		journaler_person_id: 'person-2',
		...overrides
	};
}

interface Deferred<T> {
	promise: Promise<T>;
	resolve: (value: T) => void;
	reject: (reason: unknown) => void;
}

/** Hand-controlled promise so a test can hold `grantJournal`/`revokeJournal` in flight and
 *  fire a second event before the first resolves — the only way to see whether the handler
 *  itself guards against re-entry, as opposed to the markup's `disabled={...}`, which a
 *  directly-dispatched event bypasses regardless of what the DOM currently shows. */
function deferred<T>(): Deferred<T> {
	let resolve!: (value: T) => void;
	let reject!: (reason: unknown) => void;
	const promise = new Promise<T>((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

beforeEach(() => {
	vi.clearAllMocks();
	vi.mocked(takeIssued).mockReturnValue(null);
	vi.mocked(listPeople).mockResolvedValue([person()]);
	vi.mocked(listLinks).mockResolvedValue([]);
	vi.mocked(listDevices).mockResolvedValue([]);
	vi.mocked(listPersonGrants).mockResolvedValue([]);
	vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());
	vi.mocked(removePerson).mockResolvedValue(person());
	vi.mocked(restorePerson).mockResolvedValue(person());
});

describe('contact block autosave with no rollback on a failed PATCH', () => {
	it('a rejected toggle shows the generic error but leaves the checkbox at the user’s click, not the server value', async () => {
		vi.mocked(patchPersonContact).mockRejectedValue(new ApiError(500, 'Something went wrong.'));

		mount(PersonPage);
		const nudgeToggle = await screen.findByTestId<HTMLInputElement>('person-notify-nudge');
		expect(nudgeToggle.checked).toBe(true);

		await fireEvent.click(nudgeToggle);

		expect(patchPersonContact).toHaveBeenCalledWith('person-1', { nudge: false });
		expect(await screen.findByTestId('admin-error')).toHaveTextContent('Something went wrong.');
		// The bug: the checkbox now reads "off" in the DOM even though the server still has
		// nudge=true — `person` was never reassigned, so nothing told the checkbox to revert.
		// A Steward glancing at this screen sees no toggle failed; only the banner (easy to
		// miss, and not tied to which control caused it) says anything is wrong.
		expect(nudgeToggle.checked).toBe(false);
	});

	it('a rejected email save shows the generic error but leaves the input at the typed text, not the server value', async () => {
		vi.mocked(patchPersonContact).mockRejectedValue(new ApiError(500, 'Something went wrong.'));

		mount(PersonPage);
		const emailField = await screen.findByTestId<HTMLInputElement>('person-email');
		expect(emailField.value).toBe('grandma@example.com');

		await fireEvent.change(emailField, { target: { value: 'typo@example.com' } });

		expect(patchPersonContact).toHaveBeenCalledWith('person-1', { email: 'typo@example.com' });
		expect(await screen.findByTestId('admin-error')).toHaveTextContent('Something went wrong.');
		// Same desync as the checkbox case: the field keeps showing the unsent typo rather than
		// reverting to the last value the server actually has.
		expect(emailField.value).toBe('typo@example.com');
	});

	it('a second, successful toggle after a failed one does reach the server with the right payload', async () => {
		vi.mocked(patchPersonContact)
			.mockRejectedValueOnce(new ApiError(500, 'Something went wrong.'))
			.mockResolvedValueOnce(person({ digest: true }));

		mount(PersonPage);
		const digestToggle = await screen.findByTestId<HTMLInputElement>('person-notify-digest');
		await fireEvent.click(digestToggle);
		await screen.findByTestId('admin-error');

		await fireEvent.click(digestToggle);

		expect(patchPersonContact).toHaveBeenNthCalledWith(2, 'person-1', { digest: true });
	});
});

/**
 * Backlog #4: `copyLink` (`routes/admin/people/[id]/+page.svelte`) set `copied = true` on the
 * way out of both the success path and the `catch`, so the button claimed "Copied" even when
 * the write never happened. That branch is not a corner case: `navigator.clipboard` is
 * `undefined` in any insecure context, which is the ordinary way this app is reached on the
 * family LAN (`http://nas.local:8000`) — jsdom has no `navigator.clipboard` either, so this test
 * exercises exactly that path without stubbing anything.
 */
describe('copy link is honest about whether the clipboard write happened', () => {
	it('does not claim "Copied" when navigator.clipboard is unavailable', async () => {
		vi.mocked(takeIssued).mockReturnValue(issuedLink());
		vi.mocked(qrUrl).mockResolvedValue('data:image/png;base64,');

		mount(PersonPage);
		const copyButton = await screen.findByTestId('link-copy');
		expect(copyButton).toHaveTextContent('Copy link');

		await fireEvent.click(copyButton);

		expect(copyButton).not.toHaveTextContent('Copied');
		expect(await screen.findByTestId('link-copy-failed')).toHaveTextContent(
			"Couldn't copy it for you"
		);
	});

	it('selects the link field text as a fallback so the Steward can still copy by hand', async () => {
		vi.mocked(takeIssued).mockReturnValue(issuedLink());
		vi.mocked(qrUrl).mockResolvedValue('data:image/png;base64,');

		mount(PersonPage);
		const field = await screen.findByTestId<HTMLInputElement>('link-url');
		const selectSpy = vi.spyOn(field, 'select');
		const copyButton = await screen.findByTestId('link-copy');

		await fireEvent.click(copyButton);

		expect(selectSpy).toHaveBeenCalled();
	});
});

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

describe('the landing surface picker', () => {
	it('is hidden for a single-role person', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person({
				is_steward: false,
				journals: [
					{
						journal_id: 'journal-1',
						journal_title: "Grandma's journal",
						journaler_display_name: 'Grandma',
						relation: 'writes',
						retired: false
					}
				]
			})
		]);

		mount(PersonPage);

		await screen.findByTestId('person-name');
		expect(screen.queryByTestId('surface-auto')).not.toBeInTheDocument();
	});

	it('is hidden for an ordinary Steward with no journal of their own (the boundary at exactly 1)', async () => {
		// `multiRole` is `person.roles.length > 1`. The single-role test above pins a bare
		// Journaler; this pins a bare Steward — the far more common shape in practice, since
		// most Stewards write nothing.
		vi.mocked(listPeople).mockResolvedValue([
			person({ is_steward: true, role: 'steward', journals: [] })
		]);

		mount(PersonPage);

		await screen.findByTestId('person-name');
		expect(screen.queryByTestId('surface-auto')).not.toBeInTheDocument();
	});

	it('renders for a non-Steward who both writes and reads (2 journals, no Steward leg)', async () => {
		// Pins the two-role boundary without the Steward flag contributing at all, unlike every
		// other test in this block.
		vi.mocked(listPeople).mockResolvedValue([
			person({
				is_steward: false,
				roles: ['journaler', 'viewer'],
				journals: [
					{
						journal_id: 'journal-1',
						journal_title: "Grandma's journal",
						journaler_display_name: 'Grandma',
						relation: 'writes',
						retired: false
					},
					{
						journal_id: 'journal-2',
						journal_title: "Sibling's journal",
						journaler_display_name: 'Sibling',
						relation: 'reads',
						retired: false
					}
				]
			})
		]);

		mount(PersonPage);

		expect(await screen.findByTestId('surface-auto')).toBeInTheDocument();
	});

	it('renders for a Steward who also writes, with the matching radio checked', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person({
				is_steward: true,
				roles: ['journaler', 'steward'],
				default_surface: 'journal',
				journals: [
					{
						journal_id: 'journal-1',
						journal_title: "Grandma's journal",
						journaler_display_name: 'Grandma',
						relation: 'writes',
						retired: false
					}
				]
			})
		]);

		mount(PersonPage);

		expect(await screen.findByTestId<HTMLInputElement>('surface-journal')).toBeChecked();
		expect(screen.getByTestId<HTMLInputElement>('surface-auto').checked).toBe(false);
		expect(screen.getByTestId('surface-admin')).toBeInTheDocument();
		expect(screen.getByTestId('surface-feed')).toBeInTheDocument();
	});

	it('PATCHes and re-renders from the response, with no full page refetch', async () => {
		const multiRolePerson = person({
			is_steward: true,
			roles: ['journaler', 'steward'],
			default_surface: null,
			journals: [
				{
					journal_id: 'journal-1',
					journal_title: "Grandma's journal",
					journaler_display_name: 'Grandma',
					relation: 'writes',
					retired: false
				}
			]
		});
		vi.mocked(listPeople).mockResolvedValue([multiRolePerson]);
		vi.mocked(setDefaultSurface).mockResolvedValue({
			...multiRolePerson,
			default_surface: 'journal'
		});

		mount(PersonPage);
		const journalRadio = await screen.findByTestId<HTMLInputElement>('surface-journal');
		expect(journalRadio.checked).toBe(false);

		await fireEvent.click(journalRadio);

		expect(setDefaultSurface).toHaveBeenCalledWith('person-1', 'journal');
		expect(await screen.findByTestId<HTMLInputElement>('surface-journal')).toBeChecked();
		expect(listPeople).toHaveBeenCalledTimes(1);
	});
});

describe('what they do here', () => {
	it('lists every relationship, in order', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person({
				is_steward: true,
				roles: ['journaler', 'viewer', 'steward'],
				journals: [
					{
						journal_id: 'journal-own',
						journal_title: "Grandma's journal",
						journaler_display_name: 'Grandma',
						relation: 'writes',
						retired: false
					},
					{
						journal_id: 'journal-b',
						journal_title: "Bea's journal",
						journaler_display_name: 'Bea',
						relation: 'reads',
						retired: false
					}
				]
			})
		]);

		mount(PersonPage);

		const relationships = await screen.findByTestId('person-relationships');
		const items = relationships.querySelectorAll('li');
		expect(items).toHaveLength(3);
		expect(items[0]).toHaveTextContent(strings.admin.writesJournal);
		expect(items[1]).toHaveTextContent(strings.admin.readsJournal('Bea'));
		expect(items[2]).toHaveTextContent(strings.admin.isSteward);
	});

	it('does not repeat the generic role badge above the named relationships list', async () => {
		// The header used to render `roleLabel(person)` (a generic "Reads the journal") directly
		// above `person-relationships`, which names the same relationship ("Reads Grandma's
		// journal"). For a single-relationship person that put the same fact on the page twice.
		vi.mocked(listPeople).mockResolvedValue([
			person({
				role: 'viewer',
				roles: ['viewer'],
				journals: [
					{
						journal_id: 'journal-own',
						journal_title: "Grandma's journal",
						journaler_display_name: 'Grandma',
						relation: 'reads',
						retired: false
					}
				]
			})
		]);

		mount(PersonPage);

		const relationships = await screen.findByTestId('person-relationships');
		expect(relationships).toHaveTextContent(strings.admin.readsJournal('Grandma'));
		expect(screen.queryByText(strings.admin.roleViewer)).not.toBeInTheDocument();
	});

	it("stops naming a read journal on this person's own page once its Journaler is removed", async () => {
		// Same fix as `people.test.ts::readJournals` and `adminPage.svelte.test.ts`, pinned here at
		// the real-DOM layer: a Viewer's own detail page no longer names a journal whose journaler
		// has been removed — that access is already gone.
		vi.mocked(listPeople).mockResolvedValue([
			person({
				role: 'viewer',
				roles: ['viewer'],
				journals: [
					{
						journal_id: 'journal-own',
						journal_title: "Grandma's journal",
						journaler_display_name: 'Grandma',
						relation: 'reads',
						retired: true
					}
				]
			})
		]);

		mount(PersonPage);

		const relationships = await screen.findByTestId('person-relationships');
		expect(relationships).not.toHaveTextContent(strings.admin.readsJournal('Grandma'));
		expect(relationships).toHaveTextContent(strings.admin.readsNothing);
		expect(relationships.querySelectorAll('li')).toHaveLength(1);
	});

	it('still names the journal a removed Journaler writes, so the export link keeps its context', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person({
				roles: ['journaler'],
				journals: [
					{
						journal_id: 'journal-own',
						journal_title: "Grandma's journal",
						journaler_display_name: 'Grandma',
						relation: 'writes',
						retired: true
					}
				]
			})
		]);

		mount(PersonPage);

		const relationships = await screen.findByTestId('person-relationships');
		expect(relationships).toHaveTextContent(strings.admin.writesJournal);
	});

	it('renders multiple read-journal entries in journals-array order, not alphabetised (documents current behaviour)', async () => {
		// Risk area 4 from the phase 4 handoff: `readJournals(person)` is a plain `.filter` with
		// no sort, and `{#each readJournals(person) as entry}` renders whatever order that
		// returns — which is whatever order the backend's `journals` array happens to carry.
		// This pins that "Zeta" rendering before "Alan" (an order a Steward would not expect if
		// they assumed alphabetical) is the actual current behaviour, not an oversight in the
		// test fixture.
		vi.mocked(listPeople).mockResolvedValue([
			person({
				roles: ['journaler', 'viewer'],
				journals: [
					{
						journal_id: 'journal-own',
						journal_title: "Grandma's journal",
						journaler_display_name: 'Grandma',
						relation: 'writes',
						retired: false
					},
					{
						journal_id: 'journal-z',
						journal_title: "Zeta's journal",
						journaler_display_name: 'Zeta',
						relation: 'reads',
						retired: false
					},
					{
						journal_id: 'journal-a',
						journal_title: "Alan's journal",
						journaler_display_name: 'Alan',
						relation: 'reads',
						retired: false
					}
				]
			})
		]);

		mount(PersonPage);

		const relationships = await screen.findByTestId('person-relationships');
		const items = relationships.querySelectorAll('li');
		expect(items).toHaveLength(3);
		expect(items[0]).toHaveTextContent(strings.admin.writesJournal);
		expect(items[1]).toHaveTextContent(strings.admin.readsJournal('Zeta'));
		expect(items[2]).toHaveTextContent(strings.admin.readsJournal('Alan'));
	});

	it('shows the prompts and facts links for a Steward who writes, pointing at their own journal', async () => {
		vi.mocked(listPeople).mockResolvedValue([
			person({
				is_steward: true,
				roles: ['journaler', 'steward'],
				journals: [
					{
						journal_id: 'journal-own',
						journal_title: "Grandma's journal",
						journaler_display_name: 'Grandma',
						relation: 'writes',
						retired: false
					}
				]
			})
		]);

		mount(PersonPage);

		// `$app/paths`'s `resolve` is mocked to ignore route params in this file, so the id
		// substitution itself is an e2e concern (`journalIdFromPersonPage` already exercises the
		// real thing) — this pins that a Steward who writes gets both links at all, which the
		// old `person.role === 'journaler'` check denied them.
		expect(await screen.findByTestId('person-prompts-link')).toBeInTheDocument();
		expect(screen.getByTestId('person-facts-link')).toBeInTheDocument();
	});
});

/**
 * The remove/restore section (`routes/admin/people/[id]/+page.svelte`, lines ~654-end) — the
 * "loud warning" screen the user explicitly asked for, and the one file in phase 4 not entirely
 * written by the primary session model. It had zero Vitest coverage before this pass: every
 * assertion below is new. The e2e specs (`e2e/remove-people.spec.ts`) already prove the button
 * reaches the server end to end for a viewer and for a journaler with one entry; this suite
 * covers the boundary cells e2e doesn't reach cheaply — the blocked branches, the zero-entry
 * warn-but-no-export-link branch the phase 4 handoff named as its one known gap, DOM ordering,
 * re-entry guards, and failure paths for both remove and restore.
 */
describe('taking somebody out of the family', () => {
	it('renders no "take out of the family" section at all when the block is self (issue #17)', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact({ blocked: 'self' }));

		mount(PersonPage);

		// The heading renders until the impact fetch resolves and `hideRemovalSection` flips.
		await waitFor(() =>
			expect(screen.queryByText(strings.admin.removeHeading)).not.toBeInTheDocument()
		);
		expect(screen.queryByTestId('person-remove-blocked')).not.toBeInTheDocument();
		expect(screen.queryByTestId('person-remove-disclose')).not.toBeInTheDocument();
		expect(screen.queryByTestId('person-remove')).not.toBeInTheDocument();
	});

	it('shows the last-steward-blocked reason', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact({ blocked: 'last_steward' }));

		mount(PersonPage);

		expect(await screen.findByTestId('person-remove-blocked')).toHaveTextContent(
			strings.admin.removeBlockedLastSteward
		);
		expect(screen.queryByTestId('person-remove')).not.toBeInTheDocument();
	});

	it('shows the disclosure with no warnings block for a viewer-only person with nothing to warn about', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());

		mount(PersonPage);
		await fireEvent.click(await screen.findByTestId('person-remove-disclose'));

		expect(screen.queryByTestId('person-remove-warnings')).not.toBeInTheDocument();
		expect(screen.queryByTestId('person-remove-export')).not.toBeInTheDocument();
		expect(screen.getByTestId('person-remove')).toBeInTheDocument();
	});

	it('renders warnings, then the export link, then the button — in that DOM order — for a journaler with memories and readers', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(
			impact({
				writes_journal_id: 'journal-1',
				writes_journal_title: "Grandma's journal",
				entry_count: 3,
				reader_count: 2
			})
		);

		mount(PersonPage);
		await fireEvent.click(await screen.findByTestId('person-remove-disclose'));

		const warnings = screen.getByTestId('person-remove-warnings');
		const exportLink = screen.getByTestId('person-remove-export');
		const removeButton = screen.getByTestId('person-remove');

		expect(warnings).toHaveTextContent("Grandma's journal");
		// `$app/paths`'s `resolve` is mocked to ignore route params in this file (see the
		// prompts-link test above), so the id substitution itself is an e2e concern — this only
		// pins that the link renders at all, gated correctly on entry_count.
		expect(exportLink).toHaveAttribute('href', '/admin/journals/[id]/export');
		// §7 requires the consequences to be readable before the tap: warnings, then the
		// "save a copy first" link, then the button — never the other way round.
		expect(
			warnings.compareDocumentPosition(exportLink) & Node.DOCUMENT_POSITION_FOLLOWING
		).toBeTruthy();
		expect(
			exportLink.compareDocumentPosition(removeButton) & Node.DOCUMENT_POSITION_FOLLOWING
		).toBeTruthy();
	});

	it('warns about an empty journal but offers no export link — the zero-entry branch the phase 4 handoff flagged as e2e-uncovered', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(
			impact({
				writes_journal_id: 'journal-1',
				writes_journal_title: "Grandma's journal",
				entry_count: 0
			})
		);

		mount(PersonPage);
		await fireEvent.click(await screen.findByTestId('person-remove-disclose'));

		expect(screen.getByTestId('person-remove-warnings')).toHaveTextContent(
			strings.admin.removeWritesNoEntries('Grandma')
		);
		expect(screen.queryByTestId('person-remove-export')).not.toBeInTheDocument();
		expect(screen.getByTestId('person-remove')).toBeInTheDocument();
	});

	it('removes the person, re-fetches with listPeople(true), and shows the banner and restore control', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());
		vi.mocked(listPeople)
			.mockResolvedValueOnce([person()])
			.mockResolvedValueOnce([person({ removed_at: '2026-08-20T00:00:00Z' })]);
		vi.mocked(removePerson).mockResolvedValue(person({ removed_at: '2026-08-20T00:00:00Z' }));

		mount(PersonPage);
		await fireEvent.click(await screen.findByTestId('person-remove-disclose'));
		await fireEvent.click(screen.getByTestId('person-remove'));

		expect(removePerson).toHaveBeenCalledWith('person-1');
		expect(await screen.findByTestId('person-removed-banner')).toHaveTextContent('Grandma');
		expect(await screen.findByTestId('person-restore')).toBeInTheDocument();
		expect(listPeople).toHaveBeenCalledTimes(2);
	});

	it('ignores a second click on remove while the first is still in flight', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());
		const pending = deferred<AdminPerson>();
		vi.mocked(removePerson).mockReturnValue(pending.promise);

		mount(PersonPage);
		await fireEvent.click(await screen.findByTestId('person-remove-disclose'));
		const removeButton = screen.getByTestId('person-remove');

		const first = fireEvent.click(removeButton);
		const second = fireEvent.click(removeButton);
		await Promise.all([first, second]);
		pending.resolve(person({ removed_at: '2026-08-20T00:00:00Z' }));
		await pending.promise;

		expect(removePerson).toHaveBeenCalledTimes(1);
	});

	it('shows the error and re-enables the button when removal fails, leaving the person not removed', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());
		vi.mocked(removePerson).mockRejectedValue(new ApiError(409, 'Cannot remove.'));

		mount(PersonPage);
		await fireEvent.click(await screen.findByTestId('person-remove-disclose'));
		const removeButton = screen.getByTestId<HTMLButtonElement>('person-remove');

		await fireEvent.click(removeButton);

		expect(await screen.findByTestId('admin-error')).toHaveTextContent('Cannot remove.');
		expect(removeButton.disabled).toBe(false);
		expect(screen.queryByTestId('person-removed-banner')).not.toBeInTheDocument();
	});

	it('a network-style (non-ApiError) removal failure also resets removingPerson and shows the generic error', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());
		vi.mocked(removePerson).mockRejectedValue(new TypeError('Failed to fetch'));

		mount(PersonPage);
		await fireEvent.click(await screen.findByTestId('person-remove-disclose'));
		const removeButton = screen.getByTestId<HTMLButtonElement>('person-remove');

		await fireEvent.click(removeButton);

		expect(await screen.findByTestId('admin-error')).toHaveTextContent(strings.errors.generic);
		expect(removeButton.disabled).toBe(false);
	});

	it('documents that the restore-section heading reuses the plural "People you took out" copy on a single-person screen', async () => {
		// Not a logic bug — `strings.admin.removedHeading` is authored for the list disclosure on
		// `routes/admin/+page.svelte` ("People you took out"), and this h2 reuses the same string
		// above a single Restore button for one named person. Pinned rather than fixed: a content
		// call, not a behavioural one, but worth a second pair of eyes given this is the section
		// the user asked to be unambiguous.
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());
		vi.mocked(listPeople).mockResolvedValue([person({ removed_at: '2026-08-15T00:00:00Z' })]);

		mount(PersonPage);

		expect(
			await screen.findByRole('heading', { level: 2, name: strings.admin.removedHeading })
		).toBeInTheDocument();
	});
});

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

/**
 * Backlog #11: device labels used to be derived once from a user-agent substring at
 * claim/login time and were never editable, so two devices of the same kind (e.g. two
 * iPhones) were permanently indistinguishable on this screen.
 */
describe('renaming a device', () => {
	it('an in-progress edit on one device survives a refresh triggered by a different action', async () => {
		vi.mocked(listDevices).mockResolvedValue([
			device({ id: 'd1', label: 'iPhone' }),
			device({ id: 'd2', label: 'iPad' })
		]);
		vi.mocked(revokeDevice).mockResolvedValue(
			device({ id: 'd2', label: 'iPad', is_current: false })
		);

		mount(PersonPage);
		const nameInputs = await screen.findAllByTestId<HTMLInputElement>('device-name');
		expect(nameInputs).toHaveLength(2);

		// Steward starts typing a new label for d1, but has not saved it yet.
		await fireEvent.input(nameInputs[0], { target: { value: "Grandma's new iPhone" } });
		expect(nameInputs[0].value).toBe("Grandma's new iPhone");

		// A completely unrelated action on d2 (revoking it) also calls refresh() — `deviceNames`
		// must not reseed d1 from the server's (now-stale, from the Steward's point of view) label
		// just because an unrelated row changed.
		const revokeButtons = await screen.findAllByTestId<HTMLButtonElement>('device-revoke');
		await fireEvent.click(revokeButtons[1]);

		// Wait for revoke's refresh() to actually finish (its `finally` clears `revoking`) before
		// checking that it left d1's in-flight edit alone.
		await expect.poll(() => revokeButtons[1].disabled).toBe(false);
		expect(nameInputs[0].value).toBe("Grandma's new iPhone");
	});

	it("a whitespace-only label keeps the save button disabled, matching the backend's strip-and-reject rule", async () => {
		vi.mocked(listDevices).mockResolvedValue([device({ id: 'd1', label: 'iPhone' })]);

		mount(PersonPage);
		const nameInput = await screen.findByTestId<HTMLInputElement>('device-name');
		const saveButton = await screen.findByTestId<HTMLButtonElement>('device-rename-save');
		expect(saveButton.disabled).toBe(false);

		await fireEvent.input(nameInput, { target: { value: '   ' } });

		expect(saveButton.disabled).toBe(true);
		expect(renameDevice).not.toHaveBeenCalled();
	});

	it("renaming one device does not touch another device's pending name", async () => {
		vi.mocked(listDevices)
			.mockResolvedValueOnce([
				device({ id: 'd1', label: 'iPhone' }),
				device({ id: 'd2', label: 'iPad' })
			])
			.mockResolvedValueOnce([
				device({ id: 'd1', label: 'Renamed' }),
				device({ id: 'd2', label: 'iPad' })
			]);
		vi.mocked(renameDevice).mockResolvedValue(device({ id: 'd1', label: 'Renamed' }));

		mount(PersonPage);
		const nameInputs = await screen.findAllByTestId<HTMLInputElement>('device-name');
		const saveButtons = await screen.findAllByTestId<HTMLButtonElement>('device-rename-save');

		await fireEvent.input(nameInputs[0], { target: { value: 'Renamed' } });
		await fireEvent.click(saveButtons[0]);

		await expect.poll(() => nameInputs[0].value).toBe('Renamed');
		expect(renameDevice).toHaveBeenCalledWith('d1', 'Renamed');
		expect(renameDevice).not.toHaveBeenCalledWith('d2', expect.anything());
		expect(nameInputs[1].value).toBe('iPad');
	});

	it('shows the server detail and re-enables the button when a rename is rejected (e.g. a race that let a blank through)', async () => {
		vi.mocked(listDevices).mockResolvedValue([device({ id: 'd1', label: 'iPhone' })]);
		vi.mocked(renameDevice).mockRejectedValue(new ApiError(422, "Label can't be blank."));

		mount(PersonPage);
		const nameInput = await screen.findByTestId<HTMLInputElement>('device-name');
		await fireEvent.input(nameInput, { target: { value: 'Something' } });
		const saveButton = await screen.findByTestId<HTMLButtonElement>('device-rename-save');

		await fireEvent.click(saveButton);

		expect(await screen.findByTestId('admin-error')).toHaveTextContent("Label can't be blank.");
		expect(saveButton.disabled).toBe(false);
		expect(screen.queryByTestId('device-renamed')).not.toBeInTheDocument();
	});

	it('saving the same label the device already has still round-trips through the API and confirms', async () => {
		vi.mocked(listDevices).mockResolvedValue([device({ id: 'd1', label: 'iPhone' })]);
		vi.mocked(renameDevice).mockResolvedValue(device({ id: 'd1', label: 'iPhone' }));

		mount(PersonPage);
		const saveButton = await screen.findByTestId('device-rename-save');

		await fireEvent.click(saveButton);

		expect(renameDevice).toHaveBeenCalledWith('d1', 'iPhone');
		expect(await screen.findByTestId('device-renamed')).toBeInTheDocument();
	});

	it('shows what the server stored, not what was typed, when a save is normalised', async () => {
		// `DevicePatch` on the backend strips whitespace before storing
		// (`backend/src/evertold/api/schemas/admin.py`'s `_strip` validator), so a label typed
		// with stray spaces is stored as something other than what the Steward typed.
		// `saveDeviceRename` adopts the response's label rather than leaving the field on the
		// typed text: an unadopted field would look like an in-flight edit to `reseedRecord` on
		// every later refresh, and would sit on the untrimmed text forever.
		vi.mocked(listDevices)
			.mockResolvedValueOnce([
				device({ id: 'd1', label: 'iPhone' }),
				device({ id: 'd2', label: 'iPad' })
			])
			// What renameDevice actually stored: trimmed, not what was sent on the wire.
			.mockResolvedValue([
				device({ id: 'd1', label: 'iPhone 15' }),
				device({ id: 'd2', label: 'iPad' })
			]);
		vi.mocked(renameDevice).mockResolvedValue(device({ id: 'd1', label: 'iPhone 15' }));
		vi.mocked(revokeDevice).mockResolvedValue(
			device({ id: 'd2', label: 'iPad', is_current: false })
		);

		mount(PersonPage);
		const nameInputs = await screen.findAllByTestId<HTMLInputElement>('device-name');
		await fireEvent.input(nameInputs[0], { target: { value: '  iPhone 15  ' } });
		const saveButtons = await screen.findAllByTestId<HTMLButtonElement>('device-rename-save');
		await fireEvent.click(saveButtons[0]);

		await screen.findByTestId('device-renamed');
		expect(renameDevice).toHaveBeenCalledWith('d1', '  iPhone 15  ');
		expect(nameInputs[0].value).toBe('iPhone 15');

		// And it stays agreed with the server: a wholly unrelated refresh (revoking the other
		// device) must not resurrect the typed text as though it were an unsaved edit.
		const revokeButtons = await screen.findAllByTestId<HTMLButtonElement>('device-revoke');
		await fireEvent.click(revokeButtons[1]);
		await expect.poll(() => revokeButtons[1].disabled).toBe(false);
		expect(nameInputs[0].value).toBe('iPhone 15');
	});

	it('a revoked device offers no rename control', async () => {
		// A signed-out row is frozen history — it cannot be renamed or revoked again — so it
		// renders behind the disclosure with no controls at all, unlike a live row.
		vi.mocked(listDevices).mockResolvedValue([
			device({ id: 'd1', label: 'Old iPhone', revoked_at: '2026-08-01T00:00:00Z' })
		]);

		mount(PersonPage);

		expect(await screen.findByTestId('device-revoked')).toBeInTheDocument();
		expect(screen.queryByTestId('device-name')).not.toBeInTheDocument();
		expect(screen.queryByTestId('device-rename-save')).not.toBeInTheDocument();
		expect(screen.queryByTestId('device-revoke')).not.toBeInTheDocument();
	});

	it('signing out the current device leaves for /login instead of refreshing in place', async () => {
		// The just-revoked session is also the cookie authenticating this page's own requests, so
		// a plain `refresh()` after revoking it would 401 and — before this fix — that 401 was
		// swallowed into the generic error banner, leaving the Steward stranded on a page whose
		// own session no longer exists instead of being sent to /login.
		vi.mocked(listDevices).mockResolvedValue([
			device({ id: 'd1', label: 'iPhone', is_current: true })
		]);
		vi.mocked(revokeDevice).mockResolvedValue(
			device({ id: 'd1', label: 'iPhone', is_current: true, revoked_at: '2026-08-05T00:00:00Z' })
		);

		mount(PersonPage);
		const revokeButton = await screen.findByTestId<HTMLButtonElement>('device-revoke');
		await fireEvent.click(revokeButton);

		await expect.poll(() => vi.mocked(goto).mock.calls.length).toBeGreaterThan(0);
		expect(goto).toHaveBeenCalledWith('/login', { replaceState: true });
		// Must not fall through to the generic refresh/error path for the now-dead session.
		expect(listDevices).toHaveBeenCalledTimes(1);
		expect(screen.queryByTestId('admin-error')).not.toBeInTheDocument();
	});
});

describe('device list', () => {
	it('renders a live device inline and a revoked one behind the disclosure', async () => {
		vi.mocked(listDevices).mockResolvedValue([
			device({ id: 'd1', label: 'iPhone', revoked_at: null }),
			device({ id: 'd2', label: 'Old iPad', revoked_at: '2026-08-01T00:00:00Z' })
		]);

		mount(PersonPage);

		expect(await screen.findAllByTestId('device-row')).toHaveLength(1);
		expect(screen.getByTestId('device-previous-disclose')).toHaveTextContent(
			'Signed out before (1)'
		);
		expect(screen.getAllByTestId('device-previous-row')).toHaveLength(1);
	});

	it('hides the disclosure when nothing is revoked', async () => {
		vi.mocked(listDevices).mockResolvedValue([
			device({ id: 'd1', label: 'iPhone', revoked_at: null }),
			device({ id: 'd2', label: 'iPad', revoked_at: null })
		]);

		mount(PersonPage);

		expect(await screen.findAllByTestId('device-row')).toHaveLength(2);
		expect(screen.queryByTestId('device-previous-disclose')).not.toBeInTheDocument();
	});

	it('shows noLiveDevices when every row is revoked', async () => {
		vi.mocked(listDevices).mockResolvedValue([
			device({ id: 'd1', label: 'Old iPhone', revoked_at: '2026-08-01T00:00:00Z' })
		]);

		mount(PersonPage);

		expect(await screen.findByTestId('device-none-live')).toHaveTextContent(
			strings.admin.noLiveDevices
		);
		expect(screen.queryByTestId('device-row')).not.toBeInTheDocument();
		expect(screen.getByTestId('device-previous-disclose')).toBeInTheDocument();
	});

	it('still shows the never-had-a-device empty state', async () => {
		vi.mocked(listDevices).mockResolvedValue([]);

		mount(PersonPage);

		expect(await screen.findByTestId('device-empty')).toHaveTextContent(strings.admin.noDevices);
		expect(screen.queryByTestId('device-previous-disclose')).not.toBeInTheDocument();
	});

	it('pluralises the disclosure summary for more than one signed-out device', async () => {
		vi.mocked(listDevices).mockResolvedValue([
			device({ id: 'd1', label: 'iPhone', revoked_at: null }),
			device({ id: 'd2', label: 'Old iPad', revoked_at: '2026-08-01T00:00:00Z' }),
			device({ id: 'd3', label: 'Old laptop', revoked_at: '2026-08-02T00:00:00Z' }),
			device({ id: 'd4', label: 'Old Android', revoked_at: '2026-08-03T00:00:00Z' })
		]);

		mount(PersonPage);

		expect(await screen.findByTestId('device-previous-disclose')).toHaveTextContent(
			'Signed out before (3)'
		);
		expect(screen.getAllByTestId('device-previous-row')).toHaveLength(3);
	});

	it('names each signed-out device by its label inside the disclosure', async () => {
		vi.mocked(listDevices).mockResolvedValue([
			device({ id: 'd1', label: 'Grandma’s old iPad', revoked_at: '2026-08-01T00:00:00Z' }),
			device({ id: 'd2', label: 'Lost laptop', revoked_at: '2026-08-02T00:00:00Z' })
		]);

		mount(PersonPage);

		const rows = await screen.findAllByTestId('device-previous-row');
		expect(rows[0]).toHaveTextContent('Grandma’s old iPad');
		expect(rows[1]).toHaveTextContent('Lost laptop');
		// Both rows say why they're there, not just their name.
		expect(rows[0]).toHaveTextContent(strings.admin.deviceRevoked);
		expect(rows[1]).toHaveTextContent(strings.admin.deviceRevoked);
	});

	it('keeps the server order within each list even when live and revoked rows are interleaved', async () => {
		vi.mocked(listDevices).mockResolvedValue([
			device({ id: 'd1', label: 'Newest revoked', revoked_at: '2026-08-03T00:00:00Z' }),
			device({ id: 'd2', label: 'Newest live', revoked_at: null }),
			device({ id: 'd3', label: 'Older revoked', revoked_at: '2026-08-01T00:00:00Z' }),
			device({ id: 'd4', label: 'Older live', revoked_at: null })
		]);

		mount(PersonPage);

		const nameInputs = await screen.findAllByTestId<HTMLInputElement>('device-name');
		expect(nameInputs.map((input) => input.value)).toEqual(['Newest live', 'Older live']);
		const previousRows = screen.getAllByTestId('device-previous-row');
		expect(previousRows[0]).toHaveTextContent('Newest revoked');
		expect(previousRows[1]).toHaveTextContent('Older revoked');
	});

	it('an in-flight rename edit vanishes cleanly, with no crash, when the device is revoked out from under it', async () => {
		// Named as an open risk in the phase 1 handoff: `deviceNames` is keyed off the full
		// `devices` array and `reseedRecord` only reseeds unedited rows, but the live list now
		// renders a *subset* of `devices`. If a Steward is mid-edit on a device that another
		// session revokes before they save, the row moves out of the editable list entirely on
		// the next refresh — this pins that the page does not crash, does not leave a ghost
		// input for the now-revoked device, and shows the revoked row using the server's label
		// rather than the Steward's unsaved typed text.
		vi.mocked(listDevices)
			.mockResolvedValueOnce([
				device({ id: 'd1', label: 'iPhone', revoked_at: null }),
				device({ id: 'd2', label: 'iPad', revoked_at: null })
			])
			// Someone else revoked d1 between the first load and the refresh triggered below;
			// d2 is now revoked too, as a direct result of the click below.
			.mockResolvedValueOnce([
				device({ id: 'd1', label: 'iPhone', revoked_at: '2026-08-05T00:00:00Z' }),
				device({ id: 'd2', label: 'iPad', revoked_at: '2026-08-05T00:00:01Z' })
			]);
		vi.mocked(revokeDevice).mockResolvedValue(
			device({ id: 'd2', label: 'iPad', is_current: false })
		);

		mount(PersonPage);
		const nameInputs = await screen.findAllByTestId<HTMLInputElement>('device-name');
		expect(nameInputs).toHaveLength(2);

		// Steward starts typing a new label for d1 but never saves it.
		await fireEvent.input(nameInputs[0], { target: { value: 'Unsaved edit' } });

		// Revoking d2 triggers refresh(), which is when d1's revocation (from elsewhere) is
		// first observed by this page.
		const revokeButtons = await screen.findAllByTestId<HTMLButtonElement>('device-revoke');
		await fireEvent.click(revokeButtons[1]);

		await expect.poll(() => screen.queryAllByTestId('device-row')).toHaveLength(0);
		expect(screen.queryByTestId('device-name')).not.toBeInTheDocument();
		const previousRows = screen.getAllByTestId('device-previous-row');
		expect(previousRows).toHaveLength(2);
		// The revoked row shows what the server actually has, not the Steward's abandoned typed
		// text — there is no control left through which "Unsaved edit" could ever be sent.
		expect(screen.queryByText('Unsaved edit')).not.toBeInTheDocument();
		expect(previousRows.some((row) => row.textContent?.includes('iPhone'))).toBe(true);
	});
});

describe('putting them back', () => {
	it('restores the person, re-fetches, and hides the removed banner', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());
		vi.mocked(listPeople)
			.mockResolvedValueOnce([person({ removed_at: '2026-08-15T00:00:00Z' })])
			.mockResolvedValueOnce([person({ removed_at: null })]);
		vi.mocked(restorePerson).mockResolvedValue(person({ removed_at: null }));

		mount(PersonPage);
		const restoreButton = await screen.findByTestId('person-restore');
		expect(screen.getByTestId('person-removed-banner')).toBeInTheDocument();

		await fireEvent.click(restoreButton);

		expect(restorePerson).toHaveBeenCalledWith('person-1');
		await expect.poll(() => screen.queryByTestId('person-removed-banner')).toBeNull();
		expect(await screen.findByTestId('person-remove-disclose')).toBeInTheDocument();
	});

	it('ignores a second click on restore while the first is still in flight', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());
		vi.mocked(listPeople).mockResolvedValue([person({ removed_at: '2026-08-15T00:00:00Z' })]);
		const pending = deferred<AdminPerson>();
		vi.mocked(restorePerson).mockReturnValue(pending.promise);

		mount(PersonPage);
		const restoreButton = await screen.findByTestId('person-restore');

		const first = fireEvent.click(restoreButton);
		const second = fireEvent.click(restoreButton);
		await Promise.all([first, second]);
		pending.resolve(person({ removed_at: null }));
		await pending.promise;

		expect(restorePerson).toHaveBeenCalledTimes(1);
	});

	it('shows the error and re-enables restore when it fails, leaving the person still removed', async () => {
		vi.mocked(fetchRemovalImpact).mockResolvedValue(impact());
		vi.mocked(listPeople).mockResolvedValue([person({ removed_at: '2026-08-15T00:00:00Z' })]);
		vi.mocked(restorePerson).mockRejectedValue(new ApiError(500, 'Something went wrong.'));

		mount(PersonPage);
		const restoreButton = await screen.findByTestId<HTMLButtonElement>('person-restore');

		await fireEvent.click(restoreButton);

		expect(await screen.findByTestId('admin-error')).toHaveTextContent('Something went wrong.');
		expect(restoreButton.disabled).toBe(false);
		expect(screen.getByTestId('person-removed-banner')).toBeInTheDocument();
	});
});
