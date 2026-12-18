import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import VisibilityOverride from '#lib/components/VisibilityOverride.svelte';
import type { Entry } from '#lib/api/entries.ts';
import { strings } from '#lib/strings.ts';

/**
 * The picker cannot generally pre-tick an already-`custom` entry's shares (the entry API
 * returns no share list — see the `pickedAudiences`/`pickedPeople` comment in the component and
 * the possible future share-list endpoint). `initialSharePersonId` closes the one case the caller
 * already knows without that endpoint: a private-question answer this same composer just
 * narrowed.
 */

vi.mock('#lib/api/journals.ts', () => ({
	listJournalAudiences: vi.fn(() => Promise.resolve([])),
	listJournalReaders: vi.fn(() =>
		Promise.resolve([
			{ id: 'ruth', display_name: 'Ruth' },
			{ id: 'sam', display_name: 'Sam' }
		])
	)
}));

vi.mock('#lib/sync/entries.ts', () => ({ setVisibility: vi.fn() }));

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
	attachments: [],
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

		await fireEvent.click(screen.getByTestId('visibility-toggle'));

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

		await fireEvent.click(screen.getByTestId('visibility-toggle'));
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
		await fireEvent.click(screen.getByTestId('visibility-toggle'));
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
		await fireEvent.click(screen.getByTestId('visibility-toggle'));
		boxes = screen.getAllByTestId('visibility-person') as HTMLInputElement[];
		const ruthBox = boxes.find((box) => box.closest('label')?.textContent?.includes('Ruth'));
		expect(ruthBox?.checked).toBe(true);
	});
});

describe('VisibilityOverride single control per state', () => {
	it('shows only one "choose who" control on a custom entry, not both toggle and link', () => {
		mount(VisibilityOverride, {
			props: {
				entry: CUSTOM_ENTRY,
				journalId: 'journal-1',
				onchange: vi.fn(),
				initialSharePersonId: null
			}
		});

		expect(screen.queryByTestId('visibility-choose')).toBeNull();
		expect(screen.getByTestId('visibility-toggle')).toHaveTextContent(strings.publish.chooseWho);
	});

	it('shows the secondary link alongside the toggle on a standing entry', () => {
		mount(VisibilityOverride, {
			props: {
				entry: { ...CUSTOM_ENTRY, visibility: 'standing' },
				journalId: 'journal-1',
				onchange: vi.fn(),
				initialSharePersonId: null
			}
		});

		expect(screen.getByTestId('visibility-toggle')).toHaveTextContent(strings.publish.keepPrivate);
		expect(screen.getByTestId('visibility-choose')).toHaveTextContent(strings.publish.chooseWho);
	});

	it('returns focus to the toggle when the dialog closes after the link it was opened from disappeared', async () => {
		// Opened via the secondary link while visibility is still `standing`; a real session would
		// then pick "custom" inside the dialog, which flips `entry.visibility` and — per the `{#if
		// visibility !== 'custom'}` guard above — unmounts the very link that had focus when
		// `showModal()` was called. A native `<dialog>` tries to restore focus to that invoker on
		// close; with the invoker gone, focus is left stranded on `<body>` instead of returning
		// anywhere on the page (confirmed against real Chromium: Escape-closing the dialog in that
		// state left `document.activeElement === document.body`). The component must not rely on
		// that native restoration — it has to send focus back to the toggle itself, which is the
		// one control on this screen that always exists.
		const { rerender } = mount(VisibilityOverride, {
			props: {
				entry: { ...CUSTOM_ENTRY, visibility: 'standing' },
				journalId: 'journal-1',
				onchange: vi.fn(),
				initialSharePersonId: null
			}
		});

		await fireEvent.click(screen.getByTestId('visibility-choose'));

		// The picked-custom save round-trips through `apply()` back into the `entry` prop, exactly
		// as SaveBar's `onVisibilityChange` would deliver it — simulated here by re-rendering with
		// the now-custom entry, which is what unmounts the link mid-dialog.
		await rerender({
			entry: { ...CUSTOM_ENTRY, visibility: 'custom' },
			journalId: 'journal-1',
			onchange: vi.fn(),
			initialSharePersonId: null
		});
		expect(screen.queryByTestId('visibility-choose')).toBeNull();

		await fireEvent.click(screen.getByTestId('visibility-done'));

		expect(document.activeElement).toBe(screen.getByTestId('visibility-toggle'));
		expect(document.activeElement).not.toBe(document.body);
	});
});
