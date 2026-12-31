import { fireEvent, render as mount, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import PromptsPage from '../../routes/admin/journals/[id]/prompts/+page.svelte';
import { listPeople } from '#lib/api/admin.ts';
import {
	composeJournalPrompt,
	composeSharedQuestion,
	getJournal,
	listJournalPrompts,
	reorderPrompt,
	retirePrompt
} from '#lib/api/adminPrompts.ts';
import { ApiError } from '#lib/api/client.ts';
import { listJournalFacts } from '#lib/api/facts.ts';
import type { Prompt } from '#lib/api/prompts.ts';
import { strings } from '#lib/strings.ts';
import { makeFact } from '#lib/sync/test-helpers.ts';

/**
 * The Steward's prompt panel is the one online screen that reads a genuinely growing REST
 * list (phase 3 of `plans/large-journal-scaling/`) — this pins that `has_more` renders as the
 * honest truncation line, and that a page that fits says nothing extra.
 */

vi.mock('$app/state', () => ({ page: { params: { id: 'journal-1' } } }));
vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/api/admin.ts', () => ({ listPeople: vi.fn() }));
vi.mock('#lib/api/adminPrompts.ts', () => ({
	getJournal: vi.fn(),
	listJournalPrompts: vi.fn(),
	composeJournalPrompt: vi.fn(),
	composeJournalFanout: vi.fn(),
	composeSharedQuestion: vi.fn(),
	reorderPrompt: vi.fn(),
	retirePrompt: vi.fn(),
	setCadence: vi.fn()
}));
vi.mock('#lib/api/facts.ts', () => ({ listJournalFacts: vi.fn() }));

function prompt(overrides: Partial<Prompt> & Pick<Prompt, 'id'>): Prompt {
	return {
		journal_id: 'journal-1',
		source: 'custom',
		template_text: 'What was your first job?',
		rendered_text: 'What was your first job?',
		category: null,
		author_person_id: null,
		author_display_name: null,
		author_is_steward: true,
		state: 'pile',
		visibility: 'private',
		snooze_until: null,
		offered_at: null,
		position: 0,
		about_entry_id: null,
		reservoir_prompt_id: null,
		parent_prompt_id: null,
		source_fact_id: null,
		render_context: {},
		created_at: '2026-01-01T00:00:00Z',
		updated_at: '2026-01-01T00:00:00Z',
		deleted_at: null,
		rev: 1,
		...overrides
	};
}

const journalFixture = {
	id: 'journal-1',
	journaler_person_id: 'person-jo',
	journaler_display_name: 'Marjorie',
	title: "Marjorie's journal",
	default_audience_id: null,
	cadence: 'off' as const,
	cadence_n: null,
	timezone: 'UTC',
	created_at: '2026-01-01T00:00:00Z'
};

beforeEach(() => {
	vi.clearAllMocks();
	vi.mocked(getJournal).mockResolvedValue(journalFixture);
	vi.mocked(listPeople).mockResolvedValue([
		{
			id: 'person-jo',
			display_name: 'Marjorie',
			role: 'journaler',
			journal_id: 'journal-1',
			journals: [],
			email: null,
			phone: null,
			device_count: 1,
			link_state: 'used',
			created_at: '2026-01-01T00:00:00Z'
		}
	] as unknown as Awaited<ReturnType<typeof listPeople>>);
	vi.mocked(listJournalFacts).mockResolvedValue([]);
});

describe('the prompt panel and a truncated pile', () => {
	it('names a truncated pile', async () => {
		const prompts = Array.from({ length: 100 }, (_, index) =>
			prompt({ id: `p-${index}`, position: index })
		);
		vi.mocked(listJournalPrompts).mockResolvedValue({
			items: prompts,
			has_more: true,
			next_offset: 100
		});

		mount(PromptsPage);

		expect(await screen.findByTestId('admin-prompts-truncated')).toHaveTextContent(
			strings.admin.promptsTruncated(100)
		);
	});

	it('says nothing when the pile fits', async () => {
		vi.mocked(listJournalPrompts).mockResolvedValue({
			items: [prompt({ id: 'p-1' })],
			has_more: false,
			next_offset: null
		});

		mount(PromptsPage);

		await screen.findByTestId('admin-prompt-row');
		expect(screen.queryByTestId('admin-prompts-truncated')).toBeNull();
	});

	it('names a truncated pile of exactly one shown item (the lower boundary of "truncated")', async () => {
		vi.mocked(listJournalPrompts).mockResolvedValue({
			items: [prompt({ id: 'p-1' })],
			has_more: true,
			next_offset: 1
		});

		mount(PromptsPage);

		expect(await screen.findByTestId('admin-prompts-truncated')).toHaveTextContent(
			strings.admin.promptsTruncated(1)
		);
	});

	it('renders the truncation line and the empty-pile message together when a page claims more but holds nothing groupable', async () => {
		// Handoff risk area #2, named directly: `promptsTruncated` (gated on `has_more`) and
		// `emptyPile` (gated on `groups.length === 0`) are independent conditions that could
		// render together. Not reachable today through a real server response — `has_more: true`
		// implies at least one item, and every `Prompt['state']` has a `GROUP_ORDER` entry — but a
		// server bug or a `state` value `GROUP_ORDER` doesn't yet know about would produce exactly
		// this. Pinned as current behaviour (both lines render, including the odd "first 0
		// questions" copy), not asserted as correct.
		vi.mocked(listJournalPrompts).mockResolvedValue({
			items: [],
			has_more: true,
			next_offset: 100
		});

		mount(PromptsPage);

		expect(await screen.findByTestId('admin-prompts-truncated')).toHaveTextContent(
			strings.admin.promptsTruncated(0)
		);
		expect(screen.getByTestId('admin-prompts-empty')).toBeInTheDocument();
	});
});

describe('sending one question to several journals', () => {
	const piles = { items: [prompt({ id: 'p-1' })], has_more: false, next_offset: null };

	function twoWriters(): Awaited<ReturnType<typeof listPeople>> {
		const person = (id: string, name: string, journalId: string): unknown => ({
			id,
			display_name: name,
			role: 'journaler',
			journals: [
				{
					journal_id: journalId,
					journal_title: `${name}'s journal`,
					journaler_display_name: name,
					relation: 'writes',
					retired: false
				}
			]
		});
		return [
			person('person-jo', 'Marjorie', 'journal-1'),
			person('person-al', 'Alan', 'journal-2')
		] as unknown as Awaited<ReturnType<typeof listPeople>>;
	}

	async function typeAndSend(text: string): Promise<void> {
		const box = await screen.findByTestId('admin-prompt-composer-text');
		await fireEvent.input(box, { target: { value: text } });
		await fireEvent.submit(screen.getByTestId('admin-prompt-composer'));
	}

	it('uses the shared endpoint when a journal is ticked', async () => {
		vi.mocked(listJournalPrompts).mockResolvedValue(piles);
		vi.mocked(listPeople).mockResolvedValue(twoWriters());
		vi.mocked(composeSharedQuestion).mockResolvedValue({ prompts: [] });

		mount(PromptsPage);
		await fireEvent.click(await screen.findByTestId('admin-also-ask-journal-2'));
		await typeAndSend('Tell me about the farm');

		await waitFor(() =>
			expect(composeSharedQuestion).toHaveBeenCalledWith(
				['journal-1', 'journal-2'],
				'Tell me about the farm'
			)
		);
		expect(composeJournalPrompt).not.toHaveBeenCalled();
	});

	it('leaves the composer working when the people list cannot load', async () => {
		vi.mocked(listJournalPrompts).mockResolvedValue(piles);
		vi.mocked(listPeople).mockRejectedValue(new Error('boom'));
		vi.mocked(composeJournalPrompt).mockResolvedValue(prompt({ id: 'p-2' }));

		mount(PromptsPage);
		await typeAndSend('Plain question');

		await waitFor(() =>
			expect(composeJournalPrompt).toHaveBeenCalledWith('journal-1', 'Plain question')
		);
		expect(screen.queryByTestId('admin-also-ask')).toBeNull();
	});

	it('shows the server refusal and keeps the text when a fan-out is ticked', async () => {
		vi.mocked(listJournalPrompts).mockResolvedValue(piles);
		vi.mocked(listPeople).mockResolvedValue(twoWriters());
		// A real child, so the composer treats the words as a fan-out and routes to `onfanout`.
		vi.mocked(listJournalFacts).mockResolvedValue([
			makeFact({ relation: 'child', name: 'Sam' })
		] as unknown as Awaited<ReturnType<typeof listJournalFacts>>);
		vi.mocked(composeSharedQuestion).mockRejectedValue(
			new ApiError(422, 'A shared question cannot name a group.')
		);

		mount(PromptsPage);
		await fireEvent.click(await screen.findByTestId('admin-also-ask-journal-2'));
		await typeAndSend('Hello {each child}');

		expect(await screen.findByTestId('admin-prompts-error')).toHaveTextContent(
			'A shared question cannot name a group.'
		);
		expect((screen.getByTestId('admin-prompt-composer-text') as HTMLTextAreaElement).value).toBe(
			'Hello {each child}'
		);
	});
});

describe('the typed-only variables note', () => {
	it('names every relation without its own insert chip, and none that has one', async () => {
		vi.mocked(listJournalPrompts).mockResolvedValue({
			items: [prompt({ id: 'p-1' })],
			has_more: false,
			next_offset: null
		});

		mount(PromptsPage);

		const note = await screen.findByTestId('admin-prompts-variables-help');
		// `{each friend}` is the token the bug report couldn't find any mention of anywhere in
		// the app — this is the wiring from `RELATIONS` through to the rendered DOM node, not
		// just the pure `joinLabels`/`relationLabel` functions (already covered on their own).
		expect(note).toHaveTextContent('{each friend} (friends)');
		// The rest of `TYPED_ONLY_RELATIONS` ships alongside it, generated from the same
		// `RELATIONS` array `VariableHelper`'s chips read from — a relation silently dropped
		// here (e.g. by a future edit to the exclusion filter) would be a regression.
		expect(note).toHaveTextContent('{each parent} (parents)');
		expect(note).toHaveTextContent('{each pet} (pets)');
		expect(note).toHaveTextContent('{each other} (other people)');
		// `child`/`sibling` already have their own insert chips, and `spouse` already has its own
		// `{spouse}` scalar chip, in `VariableHelper`; naming any of them again here would be the
		// redundant, un-scannable list this note exists to avoid.
		expect(note).not.toHaveTextContent('{each child}');
		expect(note).not.toHaveTextContent('{each sibling}');
		expect(note).not.toHaveTextContent('{each spouse}');
	});
});

/**
 * Backlog #15's sibling: `refresh()` reseeds the cadence form, and every write on this screen
 * ends in `refresh()` — so an unconditional reseed let retiring a question (or moving one up
 * the pile) silently discard a cadence change the Steward was still typing.
 */
describe('the cadence form and an unrelated refresh', () => {
	it('keeps an in-flight cadence edit when another action reloads the screen', async () => {
		vi.mocked(listJournalPrompts).mockResolvedValue({
			items: [prompt({ id: 'p-1' })],
			has_more: false,
			next_offset: null
		});
		vi.mocked(retirePrompt).mockResolvedValue(
			// `retire_prompt` (backend) soft-deletes rather than changing `state` — it never produces
			// a `state: 'retired'` value, which isn't a member of `PromptState` in the first place.
			prompt({ id: 'p-1', deleted_at: '2026-01-01T00:05:00Z' })
		);

		mount(PromptsPage);
		const timezoneInput = await screen.findByTestId<HTMLInputElement>('cadence-timezone');
		await fireEvent.input(timezoneInput, { target: { value: 'Europe/Oslo' } });

		// Retiring a question is not the cadence form's business, but it runs `refresh()` too.
		await fireEvent.click(await screen.findByTestId('admin-prompt-retire'));
		await fireEvent.click(await screen.findByTestId('admin-prompt-retire-yes'));

		// The announcement only lands once that refresh has finished.
		await expect
			.poll(() => screen.getByTestId('admin-prompts-announcement').textContent?.trim())
			.toBe(strings.adminPrompts.retired);
		expect(timezoneInput.value).toBe('Europe/Oslo');
	});

	it('still picks up a cadence the Steward never touched', async () => {
		vi.mocked(listJournalPrompts).mockResolvedValue({
			items: [prompt({ id: 'p-1' })],
			has_more: false,
			next_offset: null
		});
		vi.mocked(retirePrompt).mockResolvedValue(
			// `retire_prompt` (backend) soft-deletes rather than changing `state` — it never produces
			// a `state: 'retired'` value, which isn't a member of `PromptState` in the first place.
			prompt({ id: 'p-1', deleted_at: '2026-01-01T00:05:00Z' })
		);
		// The second load sees a timezone changed elsewhere; nothing on this screen edited it.
		vi.mocked(getJournal).mockResolvedValueOnce(journalFixture);
		vi.mocked(getJournal).mockResolvedValue({ ...journalFixture, timezone: 'Europe/Berlin' });

		mount(PromptsPage);
		const timezoneInput = await screen.findByTestId<HTMLInputElement>('cadence-timezone');
		expect(timezoneInput.value).toBe('UTC');

		await fireEvent.click(await screen.findByTestId('admin-prompt-retire'));
		await fireEvent.click(await screen.findByTestId('admin-prompt-retire-yes'));

		await expect
			.poll(() => screen.getByTestId('admin-prompts-announcement').textContent?.trim())
			.toBe(strings.adminPrompts.retired);
		expect(timezoneInput.value).toBe('Europe/Berlin');
	});

	it('an emptied cadence-n field (NaN) survives an unrelated refresh instead of resetting to the last saved count', async () => {
		// Svelte turns an emptied `<input type="number">` into NaN, not "" or undefined — the
		// cadence-n box only renders at all once `cadence` is `every_n_days`.
		const everyNDays = { ...journalFixture, cadence: 'every_n_days' as const, cadence_n: 3 };
		vi.mocked(getJournal).mockResolvedValue(everyNDays);
		vi.mocked(listJournalPrompts).mockResolvedValue({
			items: [prompt({ id: 'p-1' })],
			has_more: false,
			next_offset: null
		});
		vi.mocked(retirePrompt).mockResolvedValue(
			// `retire_prompt` (backend) soft-deletes rather than changing `state` — it never produces
			// a `state: 'retired'` value, which isn't a member of `PromptState` in the first place.
			prompt({ id: 'p-1', deleted_at: '2026-01-01T00:05:00Z' })
		);

		mount(PromptsPage);
		const cadenceNInput = await screen.findByTestId<HTMLInputElement>('cadence-n');
		expect(cadenceNInput.value).toBe('3');

		await fireEvent.input(cadenceNInput, { target: { value: '' } });
		expect(cadenceNInput.value).toBe('');

		await fireEvent.click(await screen.findByTestId('admin-prompt-retire'));
		await fireEvent.click(await screen.findByTestId('admin-prompt-retire-yes'));

		await expect
			.poll(() => screen.getByTestId('admin-prompts-announcement').textContent?.trim())
			.toBe(strings.adminPrompts.retired);
		expect(cadenceNInput.value).toBe('');
	});

	it('re-syncs with the server once an edit is reverted back to the value it was last seeded from', async () => {
		vi.mocked(listJournalPrompts).mockResolvedValue({
			items: [prompt({ id: 'p-1' })],
			has_more: false,
			next_offset: null
		});
		vi.mocked(retirePrompt).mockResolvedValue(
			// `retire_prompt` (backend) soft-deletes rather than changing `state` — it never produces
			// a `state: 'retired'` value, which isn't a member of `PromptState` in the first place.
			prompt({ id: 'p-1', deleted_at: '2026-01-01T00:05:00Z' })
		);
		// Another Steward (or tab) changes the timezone between the two loads.
		vi.mocked(getJournal).mockResolvedValueOnce(journalFixture);
		vi.mocked(getJournal).mockResolvedValue({ ...journalFixture, timezone: 'Europe/Berlin' });

		mount(PromptsPage);
		const timezoneInput = await screen.findByTestId<HTMLInputElement>('cadence-timezone');
		expect(timezoneInput.value).toBe('UTC');

		await fireEvent.input(timezoneInput, { target: { value: 'Europe/Oslo' } });
		// ...then reverted, before ever saving, back to exactly what it was seeded from.
		await fireEvent.input(timezoneInput, { target: { value: 'UTC' } });

		await fireEvent.click(await screen.findByTestId('admin-prompt-retire'));
		await fireEvent.click(await screen.findByTestId('admin-prompt-retire-yes'));

		await expect
			.poll(() => screen.getByTestId('admin-prompts-announcement').textContent?.trim())
			.toBe(strings.adminPrompts.retired);
		// Once the field matches what it was last seeded from, reseedValue can no longer tell it
		// apart from an untouched field, so it correctly picks up the server's real value again.
		expect(timezoneInput.value).toBe('Europe/Berlin');
	});

	it('retire confirmation shows both confirm and cancel buttons, and cancel returns to initial state', async () => {
		vi.mocked(listJournalPrompts).mockResolvedValue({
			items: [prompt({ id: 'prompt-1' })],
			has_more: false,
			next_offset: null
		});

		mount(PromptsPage);
		await expect.poll(() => screen.findByTestId('admin-prompt-retire')).toBeInTheDocument();

		// Click retire to enter confirmation state
		await fireEvent.click(screen.getByTestId('admin-prompt-retire'));
		await expect.poll(() => screen.findByTestId('admin-prompt-retire-cancel')).toBeInTheDocument();

		// Verify both buttons exist in confirmation state
		expect(screen.getByTestId('admin-prompt-retire-yes')).toBeInTheDocument();
		expect(screen.getByTestId('admin-prompt-retire-cancel')).toBeInTheDocument();
		expect(screen.getByTestId('admin-prompt-retire-confirm')).toBeInTheDocument();

		// Click cancel to return to initial state
		await fireEvent.click(screen.getByTestId('admin-prompt-retire-cancel'));

		// Confirmation should be hidden and initial button should be visible again
		expect(screen.queryByTestId('admin-prompt-retire-confirm')).not.toBeInTheDocument();
		expect(screen.getByTestId('admin-prompt-retire')).toBeInTheDocument();
	});
});

describe('reordering the pile', () => {
	it('moving down marks only that arrow', async () => {
		vi.mocked(listJournalPrompts).mockResolvedValue({
			items: [prompt({ id: 'p-1', position: 0 }), prompt({ id: 'p-2', position: 1 })],
			has_more: false,
			next_offset: null
		});
		vi.mocked(reorderPrompt).mockReturnValue(new Promise(() => {}));
		mount(PromptsPage);
		const [down] = await screen.findAllByTestId('admin-prompt-down');

		await fireEvent.click(down!);

		expect(down).toHaveAttribute('data-busy');
		expect(down).toHaveTextContent(strings.busy.working);
		for (const up of screen.getAllByTestId('admin-prompt-up')) {
			expect(up).not.toHaveAttribute('data-busy');
		}
	});
});
