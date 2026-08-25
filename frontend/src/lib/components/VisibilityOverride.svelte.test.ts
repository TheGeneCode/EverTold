import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import VisibilityOverride from '$lib/components/VisibilityOverride.svelte';
import type { Entry } from '$lib/api/entries';

/**
 * The picker cannot generally pre-tick an already-`custom` entry's shares (the entry API
 * returns no share list — see the `pickedAudiences`/`pickedPeople` comment in the component and
 * FUTURE-IDEAS.md). `initialSharePersonId` closes the one case the caller already knows without
 * that endpoint: a private-question answer this same composer just narrowed.
 */

vi.mock('$lib/api/journals', () => ({
	listJournalAudiences: vi.fn(() => Promise.resolve([])),
	listJournalReaders: vi.fn(() =>
		Promise.resolve([
			{ id: 'ruth', display_name: 'Ruth' },
			{ id: 'sam', display_name: 'Sam' }
		])
	)
}));

vi.mock('$lib/sync/entries', () => ({ setVisibility: vi.fn() }));

const CUSTOM_ENTRY: Entry = {
	id: 'entry-1',
	journal_id: 'journal-1',
	title: null,
	body: 'Our secret answer',
	status: 'draft',
	visibility: 'custom',
	occurred_precision: 'unknown',
	occurred_start: null,
	occurred_end: null,
	era_label: null,
	answered_prompt_id: 'prompt-1',
	answered_prompt_text: null,
	conflict_of_entry_id: null,
	created_at: '2026-08-25T00:00:00Z',
	updated_at: '2026-08-25T00:00:00Z',
	deleted_at: null,
	rev: 0
};

describe('VisibilityOverride initial share pre-tick', () => {
	it('pre-ticks the narrowed asker the first time the picker opens on a custom entry', async () => {
		mount(VisibilityOverride, {
			props: {
				entry: CUSTOM_ENTRY,
				journalId: 'journal-1',
				onchange: vi.fn(),
				initialSharePersonId: 'ruth'
			}
		});

		await fireEvent.click(screen.getByTestId('visibility-choose'));

		await screen.findAllByTestId('visibility-person');
		const boxes = screen.getAllByTestId('visibility-person') as HTMLInputElement[];
		const ruthBox = boxes.find((box) => box.closest('label')?.textContent?.includes('Ruth'));
		const samBox = boxes.find((box) => box.closest('label')?.textContent?.includes('Sam'));

		expect(ruthBox?.checked).toBe(true);
		expect(samBox?.checked).toBe(false);
	});

	it('does not pre-tick anything when no narrowing applies', async () => {
		mount(VisibilityOverride, {
			props: {
				entry: CUSTOM_ENTRY,
				journalId: 'journal-1',
				onchange: vi.fn(),
				initialSharePersonId: null
			}
		});

		await fireEvent.click(screen.getByTestId('visibility-choose'));
		await screen.findAllByTestId('visibility-person');
		const boxes = screen.getAllByTestId('visibility-person') as HTMLInputElement[];

		expect(boxes.every((box) => !box.checked)).toBe(true);
	});

	it('still seeds the pre-tick if the asker id arrives only after the first open', async () => {
		// `EntryEditor`'s `answeredPrompt` mirror read is async (write/+page.svelte's `getPrompt`
		// effect), so `initialSharePersonId` can still be null the moment the picker is first
		// opened. The `seededInitialShare` guard only spends itself on an open that actually had
		// an id to seed, so a later open — once the prop resolves — still gets one shot.
		const { rerender } = mount(VisibilityOverride, {
			props: {
				entry: CUSTOM_ENTRY,
				journalId: 'journal-1',
				onchange: vi.fn(),
				initialSharePersonId: null
			}
		});

		// First open: the asker id has not arrived yet, so nobody gets pre-ticked, but the
		// guard is not spent — there was nothing to seed.
		await fireEvent.click(screen.getByTestId('visibility-choose'));
		await screen.findAllByTestId('visibility-person');
		let boxes = screen.getAllByTestId('visibility-person') as HTMLInputElement[];
		expect(boxes.every((box) => !box.checked)).toBe(true);

		await fireEvent.click(screen.getByTestId('visibility-done'));
		await rerender({
			entry: CUSTOM_ENTRY,
			journalId: 'journal-1',
			onchange: vi.fn(),
			initialSharePersonId: 'ruth'
		});

		// Second open: the asker id has resolved, and the guard was never spent, so Ruth is
		// pre-ticked now.
		await fireEvent.click(screen.getByTestId('visibility-choose'));
		boxes = screen.getAllByTestId('visibility-person') as HTMLInputElement[];
		const ruthBox = boxes.find((box) => box.closest('label')?.textContent?.includes('Ruth'));
		expect(ruthBox?.checked).toBe(true);
	});
});
