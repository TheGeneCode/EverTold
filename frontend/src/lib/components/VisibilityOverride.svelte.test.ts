import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import VisibilityOverride from '#lib/components/VisibilityOverride.svelte';
import type { Entry } from '#lib/api/entries.ts';
import { strings } from '#lib/strings.ts';
import { setVisibility } from '#lib/sync/entries.ts';

/** The picker opens pre-ticked from the entry's mirrored share targets. */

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
	it('pre-ticks the entry’s shared person when the picker opens on a custom entry', async () => {
		mount(VisibilityOverride, {
			props: {
				entry: { ...CUSTOM_ENTRY, audience_ids: [], person_ids: ['ruth'] },
				journalId: 'journal-1',
				onchange: vi.fn()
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

	it('does not pre-tick anything when the entry has no disclosed targets', async () => {
		mount(VisibilityOverride, {
			props: {
				entry: { ...CUSTOM_ENTRY, audience_ids: null, person_ids: null },
				journalId: 'journal-1',
				onchange: vi.fn()
			}
		});

		await fireEvent.click(screen.getByTestId('visibility-toggle'));
		await screen.findAllByTestId('visibility-person');
		const boxes = screen.getAllByTestId('visibility-person') as HTMLInputElement[];

		expect(boxes.every((box) => !box.checked)).toBe(true);
	});

	it('keeps the seeded selection when the entry prop changes after the first open', async () => {
		const { rerender } = mount(VisibilityOverride, {
			props: {
				entry: { ...CUSTOM_ENTRY, audience_ids: [], person_ids: ['ruth'] },
				journalId: 'journal-1',
				onchange: vi.fn()
			}
		});

		await fireEvent.click(screen.getByTestId('visibility-toggle'));
		await screen.findAllByTestId('visibility-person');
		await fireEvent.click(screen.getByTestId('visibility-done'));
		await rerender({
			entry: { ...CUSTOM_ENTRY, audience_ids: [], person_ids: ['sam'] },
			journalId: 'journal-1',
			onchange: vi.fn()
		});

		// Seeded once per mount: the second open does not reseed from the new prop.
		await fireEvent.click(screen.getByTestId('visibility-toggle'));
		const boxes = screen.getAllByTestId('visibility-person') as HTMLInputElement[];
		const ruthBox = boxes.find((box) => box.closest('label')?.textContent?.includes('Ruth'));
		const samBox = boxes.find((box) => box.closest('label')?.textContent?.includes('Sam'));
		expect(ruthBox?.checked).toBe(true);
		expect(samBox?.checked).toBe(false);
	});
});

describe('VisibilityOverride single control per state', () => {
	it('shows only one "choose who" control on a custom entry, not both toggle and link', () => {
		mount(VisibilityOverride, {
			props: {
				entry: CUSTOM_ENTRY,
				journalId: 'journal-1',
				onchange: vi.fn()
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
				onchange: vi.fn()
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
				onchange: vi.fn()
			}
		});

		await fireEvent.click(screen.getByTestId('visibility-choose'));

		// The picked-custom save round-trips through `apply()` back into the `entry` prop, exactly
		// as SaveBar's `onVisibilityChange` would deliver it — simulated here by re-rendering with
		// the now-custom entry, which is what unmounts the link mid-dialog.
		await rerender({
			entry: { ...CUSTOM_ENTRY, visibility: 'custom' },
			journalId: 'journal-1',
			onchange: vi.fn()
		});
		expect(screen.queryByTestId('visibility-choose')).toBeNull();

		await fireEvent.click(screen.getByTestId('visibility-done'));

		expect(document.activeElement).toBe(screen.getByTestId('visibility-toggle'));
		expect(document.activeElement).not.toBe(document.body);
	});
});

describe('VisibilityOverride busy toggle', () => {
	it('says it is saving while the change is written', async () => {
		vi.mocked(setVisibility).mockReturnValue(new Promise<never>(() => {}));
		mount(VisibilityOverride, {
			props: {
				entry: { ...CUSTOM_ENTRY, visibility: 'private' },
				journalId: 'journal-1',
				onchange: vi.fn()
			}
		});
		const toggle = screen.getByTestId('visibility-toggle');

		await fireEvent.click(toggle);

		expect(toggle).toBeDisabled();
		expect(toggle).toHaveAttribute('data-busy');
		expect(toggle).toHaveTextContent(strings.busy.saving);
	});
});
