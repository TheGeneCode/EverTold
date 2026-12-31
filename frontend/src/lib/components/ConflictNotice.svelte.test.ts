import { render as mount, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import ConflictNotice from '#lib/components/ConflictNotice.svelte';
import { pendingConflicts, type ConflictPair } from '#lib/sync/conflicts.ts';
import type { MirrorEntry } from '#lib/sync/db.ts';
import { engine } from '#lib/sync/engine.ts';
import { pointer } from '#lib/testing/pointer.ts';

/**
 * The banner is ambient status chrome, same class as the header and tab bar around it — it
 * must never survive onto a printed keepsake (layout.css `@media print { .no-print { ... } }`).
 */

vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('$app/navigation', () => ({ afterNavigate: vi.fn() }));
vi.mock('#lib/sync/engine.ts', () => ({ engine: { subscribe: vi.fn(() => vi.fn()) } }));
vi.mock('#lib/sync/conflicts.ts', async () => {
	const actual =
		await vi.importActual<typeof import('#lib/sync/conflicts.ts')>('#lib/sync/conflicts.ts');
	return { ...actual, pendingConflicts: vi.fn() };
});

function entry(overrides: Partial<MirrorEntry> = {}): MirrorEntry {
	return {
		id: 'e-kept',
		journal_id: 'j-1',
		title: 'The wedding',
		body: 'text',
		status: 'published',
		visibility: 'journal',
		occurred_precision: 'none',
		occurred_start: null,
		occurred_end: null,
		era_label: null,
		answered_prompt_id: null,
		answered_prompt_text: null,
		conflict_of_entry_id: null,
		created_at: '2026-01-01T00:00:00Z',
		updated_at: '2026-01-01T00:00:00Z',
		deleted_at: null,
		rev: 1,
		is_deleted: 0,
		is_conflict: 0,
		...overrides
	} as MirrorEntry;
}

function pair(overrides: Partial<ConflictPair> = {}): ConflictPair {
	return {
		kept: entry({ id: 'e-kept' }),
		other: entry({ id: 'e-other', conflict_of_entry_id: 'e-kept' }),
		...overrides
	};
}

describe('the conflict notice', () => {
	it('is marked no-print, so it never bleeds onto a printed keepsake', async () => {
		vi.mocked(pendingConflicts).mockResolvedValue([pair()]);

		mount(ConflictNotice);

		const notice = await screen.findByTestId('conflict-notice');
		expect(notice.className.split(/\s+/)).toContain('no-print');
	});

	it('waits for the finger to lift before pushing the screen down', async () => {
		vi.mocked(pendingConflicts).mockResolvedValue([]);
		mount(ConflictNotice);
		await vi.waitFor(() => expect(engine.subscribe).toHaveBeenCalled());
		const synced = vi.mocked(engine.subscribe).mock.lastCall![0] as () => void;

		pointer('pointerdown');
		vi.mocked(pendingConflicts).mockResolvedValue([pair()]);
		synced();
		await new Promise((done) => setTimeout(done, 20));
		expect(screen.queryByTestId('conflict-notice')).toBeNull();

		pointer('pointerup');
		pointer('click');
		expect(await screen.findByTestId('conflict-notice')).toBeInTheDocument();
	});
});
