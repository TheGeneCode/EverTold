import { render as mount, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import ConflictNotice from '$lib/components/ConflictNotice.svelte';
import { pendingConflicts, type ConflictPair } from '$lib/sync/conflicts';
import type { MirrorEntry } from '$lib/sync/db';

/**
 * The banner is ambient status chrome, same class as the header and tab bar around it — it
 * must never survive onto a printed keepsake (layout.css `@media print { .no-print { ... } }`).
 */

vi.mock('$app/paths', () => ({
	resolve: (path: string, params?: Record<string, string>) => `/conflicts/${params?.id ?? ''}`
}));
vi.mock('$app/navigation', () => ({ afterNavigate: vi.fn() }));
vi.mock('$lib/sync/engine', () => ({ engine: { subscribe: vi.fn(() => vi.fn()) } }));
vi.mock('$lib/sync/conflicts', async () => {
	const actual = await vi.importActual<typeof import('$lib/sync/conflicts')>('$lib/sync/conflicts');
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
});
