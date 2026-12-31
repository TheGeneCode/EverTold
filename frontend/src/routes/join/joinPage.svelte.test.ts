import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import JoinPage from './+page.svelte';
import { goto } from '$app/navigation';
import { ApiError } from '#lib/api/client.ts';
import { claim, saveMyEmail, type ClaimResult } from '#lib/api/auth.ts';
import { resetClaimIntent, takeClaimIntent } from '#lib/boot/claimIntent.ts';
import { strings } from '#lib/strings.ts';

/**
 * Phase 2 of viewer-becomes-journaler added `returning` to `ClaimResult` and this page picks
 * a "welcome back" copy variant off it (`journalerReturningGreeting`/`viewerReturningGreeting`
 * and their bodies) — a feature this file had zero test coverage for before now, `returning`
 * included. The one cell the handoff specifically flagged as untested: `result.returning` is
 * `undefined` for any older or mismatched API response (nothing in `ClaimResult` requires the
 * field), and `result.returning ? ... : ...` in the template treats `undefined` as falsy —
 * so an old response must render the *first-time* greeting, never throw, and never render the
 * returning copy. That is asserted explicitly below alongside the `true`/`false` cells.
 */

vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/api/auth.ts', () => ({ claim: vi.fn(), saveMyEmail: vi.fn() }));

function claimResult(overrides: Partial<ClaimResult> = {}): ClaimResult {
	return {
		role: 'journaler',
		person_name: 'Grandma',
		journal_title: "Grandma's journal",
		journaler_name: null,
		steward_name: 'Sam',
		returning: false,
		...overrides
	} as ClaimResult;
}

beforeEach(() => {
	vi.mocked(claim).mockReset();
	vi.mocked(saveMyEmail).mockReset().mockResolvedValue({
		id: 'p1',
		display_name: 'Uncle Ray',
		is_steward: false,
		email: null,
		phone: null,
		default_surface: null
	});
	vi.mocked(goto).mockReset();
	window.location.hash = '';
	resetClaimIntent();
});

describe('the join page — missing token', () => {
	it('shows the missing-token copy with no hash at all, and never calls claim()', async () => {
		mount(JoinPage);

		await screen.findByTestId('join-unusable');
		expect(screen.getByTestId('join-unusable')).toHaveTextContent(strings.join.missingToken);
		expect(claim).not.toHaveBeenCalled();
	});

	it('strips the hash from the URL immediately, even before claim() resolves', async () => {
		window.location.hash = '#a-raw-token';
		vi.mocked(claim).mockReturnValue(new Promise(() => {})); // never resolves

		mount(JoinPage);

		expect(location.hash).toBe('');
	});
});

describe('the join page — unusable / failure', () => {
	it('shows the unusable copy and names the steward from the 400 body', async () => {
		window.location.hash = '#a-raw-token';
		vi.mocked(claim).mockRejectedValue(new ApiError(400, 'unusable', { steward_name: 'Pat' }));

		mount(JoinPage);

		const unusable = await screen.findByTestId('join-unusable');
		expect(unusable).toHaveTextContent(strings.join.unusableTitle);
		expect(document.body.textContent).toContain(strings.join.unusableBody('Pat'));
	});

	it('falls back to the default steward name when the error carries no body', async () => {
		window.location.hash = '#a-raw-token';
		vi.mocked(claim).mockRejectedValue(new TypeError('network down'));

		mount(JoinPage);

		await screen.findByTestId('join-unusable');
		expect(document.body.textContent).toContain(
			strings.join.unusableBody('the person who set this up')
		);
	});
});

describe('the join page — steward phase', () => {
	it('greets a steward and never reads `returning`', async () => {
		window.location.hash = '#a-raw-token';
		vi.mocked(claim).mockResolvedValue(claimResult({ role: 'steward', person_name: 'Sam' }));

		mount(JoinPage);

		expect(await screen.findByTestId('join-greeting')).toHaveTextContent(
			strings.join.stewardGreeting('Sam')
		);
		expect(screen.getByText(strings.join.stewardBody)).toBeInTheDocument();
	});
});

describe('the join page — journaler phase, `returning` boundary', () => {
	it('returning: false renders the first-time greeting and body', async () => {
		window.location.hash = '#a-raw-token';
		vi.mocked(claim).mockResolvedValue(
			claimResult({ role: 'journaler', person_name: 'Grandma', returning: false })
		);

		mount(JoinPage);

		expect(await screen.findByTestId('join-greeting')).toHaveTextContent(
			strings.join.journalerGreeting('Grandma')
		);
		expect(screen.getByText(strings.join.journalerBody)).toBeInTheDocument();
		expect(screen.queryByText(strings.join.journalerReturningBody)).not.toBeInTheDocument();
	});

	it('returning: true renders the "welcome back" greeting and body', async () => {
		window.location.hash = '#a-raw-token';
		vi.mocked(claim).mockResolvedValue(
			claimResult({ role: 'journaler', person_name: 'Grandma', returning: true })
		);

		mount(JoinPage);

		expect(await screen.findByTestId('join-greeting')).toHaveTextContent(
			strings.join.journalerReturningGreeting('Grandma')
		);
		expect(screen.getByText(strings.join.journalerReturningBody)).toBeInTheDocument();
	});

	it('returning: undefined (an older/mismatched API response) degrades to the first-time greeting, not a crash', async () => {
		window.location.hash = '#a-raw-token';
		const withoutReturning: Omit<ClaimResult, 'returning'> = {
			role: 'journaler',
			person_name: 'Grandma',
			journal_title: "Grandma's journal",
			journaler_name: null,
			steward_name: 'Sam'
		};
		vi.mocked(claim).mockResolvedValue(withoutReturning as ClaimResult);

		mount(JoinPage);

		expect(await screen.findByTestId('join-greeting')).toHaveTextContent(
			strings.join.journalerGreeting('Grandma')
		);
		expect(screen.queryByText(strings.join.journalerReturningBody)).not.toBeInTheDocument();
	});
});

describe('the join page — viewer phase, `returning` boundary', () => {
	it('returning: false renders the first-time greeting and body', async () => {
		window.location.hash = '#a-raw-token';
		vi.mocked(claim).mockResolvedValue(
			claimResult({ role: 'viewer', journaler_name: 'Grandma', returning: false })
		);

		mount(JoinPage);

		expect(await screen.findByTestId('join-greeting')).toHaveTextContent(
			strings.join.viewerGreeting('Grandma')
		);
		expect(screen.getByText(strings.join.viewerBody)).toBeInTheDocument();
	});

	it('returning: true renders the "you\'re back in" greeting and body', async () => {
		window.location.hash = '#a-raw-token';
		vi.mocked(claim).mockResolvedValue(
			claimResult({ role: 'viewer', journaler_name: 'Grandma', returning: true })
		);

		mount(JoinPage);

		expect(await screen.findByTestId('join-greeting')).toHaveTextContent(
			strings.join.viewerReturningGreeting('Grandma')
		);
		expect(screen.getByText(strings.join.viewerReturningBody)).toBeInTheDocument();
	});

	it('returning: undefined degrades to the first-time viewer greeting, not a crash', async () => {
		window.location.hash = '#a-raw-token';
		const withoutReturning: Omit<ClaimResult, 'returning'> = {
			role: 'viewer',
			person_name: 'Uncle Ray',
			journal_title: "Grandma's journal",
			journaler_name: 'Grandma',
			steward_name: 'Sam'
		};
		vi.mocked(claim).mockResolvedValue(withoutReturning as ClaimResult);

		mount(JoinPage);

		expect(await screen.findByTestId('join-greeting')).toHaveTextContent(
			strings.join.viewerGreeting('Grandma')
		);
		expect(screen.queryByText(strings.join.viewerReturningBody)).not.toBeInTheDocument();
	});

	it('falls back to the journal title when no journaler name is given, returning-variant included', async () => {
		window.location.hash = '#a-raw-token';
		vi.mocked(claim).mockResolvedValue(
			claimResult({
				role: 'viewer',
				journaler_name: null,
				journal_title: 'your journal',
				returning: true
			})
		);

		mount(JoinPage);

		expect(await screen.findByTestId('join-greeting')).toHaveTextContent(
			strings.join.viewerReturningGreeting('your journal')
		);
	});
});

describe('the join page — mount guard', () => {
	it('calls claim() only once even across a re-render', async () => {
		window.location.hash = '#a-raw-token';
		vi.mocked(claim).mockResolvedValue(claimResult());

		const { rerender } = mount(JoinPage);
		await screen.findByTestId('join-greeting');

		await rerender({});

		expect(claim).toHaveBeenCalledTimes(1);
	});
});

describe('the join page — claim intent', () => {
	it("the viewer greeting's action records a viewer intent", async () => {
		window.location.hash = '#a-raw-token';
		vi.mocked(claim).mockResolvedValue(claimResult({ role: 'viewer', journaler_name: 'Ruth' }));

		mount(JoinPage);
		await screen.findByTestId('join-greeting');
		await fireEvent.click(screen.getByTestId('join-email-skip'));

		expect(goto).toHaveBeenCalledWith('/');
		expect(takeClaimIntent()).toBe('feed');
	});

	it('saving an email still records the intent', async () => {
		window.location.hash = '#a-raw-token';
		vi.mocked(claim).mockResolvedValue(claimResult({ role: 'viewer', journaler_name: 'Ruth' }));
		vi.mocked(saveMyEmail).mockResolvedValue({
			id: 'p1',
			display_name: 'Uncle Ray',
			is_steward: false,
			email: 'ray@example.com',
			phone: null,
			default_surface: null
		});

		mount(JoinPage);
		await screen.findByTestId('join-greeting');
		await fireEvent.click(screen.getByTestId('join-email-save'));

		expect(takeClaimIntent()).toBe('feed');
	});

	it('a failed email save still records the intent', async () => {
		window.location.hash = '#a-raw-token';
		vi.mocked(claim).mockResolvedValue(claimResult({ role: 'viewer', journaler_name: 'Ruth' }));
		vi.mocked(saveMyEmail).mockRejectedValue(new Error('network down'));

		mount(JoinPage);
		await screen.findByTestId('join-greeting');
		await fireEvent.click(screen.getByTestId('join-email-save'));

		expect(takeClaimIntent()).toBe('feed');
	});

	it('the journaler action records a journal intent', async () => {
		window.location.hash = '#a-raw-token';
		vi.mocked(claim).mockResolvedValue(claimResult({ role: 'journaler' }));

		mount(JoinPage);
		await screen.findByTestId('join-greeting');
		await fireEvent.click(screen.getByTestId('join-action'));

		expect(takeClaimIntent()).toBe('journal');
	});

	it('the steward action records an admin intent', async () => {
		window.location.hash = '#a-raw-token';
		vi.mocked(claim).mockResolvedValue(claimResult({ role: 'steward' }));

		mount(JoinPage);
		await screen.findByTestId('join-greeting');
		await fireEvent.click(screen.getByTestId('join-action'));

		expect(takeClaimIntent()).toBe('admin');
	});
});

describe('the join page — busy buttons', () => {
	beforeEach(() => {
		window.location.hash = '#a-raw-token';
		vi.mocked(claim).mockResolvedValue(claimResult({ role: 'viewer', journaler_name: 'Ruth' }));
	});

	it('saving an email marks that button and runs once', async () => {
		vi.mocked(saveMyEmail).mockReturnValue(new Promise(() => {}));
		mount(JoinPage);
		const save = await screen.findByTestId('join-email-save');

		await fireEvent.click(save);
		await fireEvent.click(save);

		expect(saveMyEmail).toHaveBeenCalledTimes(1);
		expect(save).toHaveAttribute('data-busy');
		expect(save).toHaveTextContent(strings.busy.saving);
		const skip = screen.getByTestId('join-email-skip');
		expect(skip).toBeDisabled();
		expect(skip).not.toHaveAttribute('data-busy');
	});

	it('skipping marks the skip button, not save, and blocks both', async () => {
		vi.mocked(goto).mockReturnValue(new Promise(() => {}));
		mount(JoinPage);
		const skip = await screen.findByTestId('join-email-skip');

		await fireEvent.click(skip);

		const save = screen.getByTestId('join-email-save');
		expect(skip).toHaveAttribute('data-busy');
		expect(skip).toHaveTextContent(strings.busy.working);
		expect(save).toBeDisabled();
		expect(save).not.toHaveAttribute('data-busy');
	});

	it('a failed email save still opens the app', async () => {
		vi.mocked(saveMyEmail).mockRejectedValue(new Error('network down'));
		mount(JoinPage);
		const save = await screen.findByTestId('join-email-save');

		await fireEvent.click(save);

		await vi.waitFor(() => expect(goto).toHaveBeenCalledWith('/'));
		await vi.waitFor(() => expect(save).toBeEnabled());
		expect(document.querySelector('button[data-busy]')).toBeNull();
	});
});
