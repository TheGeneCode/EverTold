import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import FactForm from '#lib/components/FactForm.svelte';
import { db, type MirrorFact } from '#lib/sync/db.ts';
import { makeFact } from '#lib/sync/test-helpers.ts';
import { strings } from '#lib/strings.ts';

/**
 * The rule this component exists to keep: an elder never loses an answer, and never has to
 * press anything to keep one.
 *
 * Asserted against the *real* mirror and outbox rather than a mocked facade, because "it called
 * saveFact" is not the promise — "it is on this phone and queued to be sent" is. Only the engine
 * is stubbed, so these run without a network and without racing a push.
 */

vi.mock('#lib/sync/engine.ts', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('#lib/sync/api.ts', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));

const JOURNAL = 'journal-1';

function props(over: Record<string, unknown> = {}) {
	return { journalId: JOURNAL, facts: [], journalerName: 'Marjorie', ...over };
}

async function typeInto(testId: string, value: string, index = 0): Promise<HTMLInputElement> {
	const field = screen.getAllByTestId(testId)[index] as HTMLInputElement;
	await fireEvent.input(field, { target: { value } });
	return field;
}

describe('autosave', () => {
	beforeEach(async () => {
		vi.clearAllMocks();
		await db.facts.clear();
		await db.outbox.clear();
	});

	it('FactForm autosaves an answer on blur', async () => {
		mount(FactForm, { props: props() });

		const year = await typeInto('fact-input-birth', '1942');
		await fireEvent.blur(year);

		await vi.waitFor(async () => expect(await db.facts.count()).toBe(1));
		expect((await db.facts.toArray())[0]).toMatchObject({
			journal_id: JOURNAL,
			role: 'self',
			kind: 'person',
			name: 'Marjorie',
			birth_year: 1942
		});
		expect(await db.outbox.count()).toBe(1);
	});

	it('FactForm skips an empty slot without writing', async () => {
		mount(FactForm, { props: props() });

		await fireEvent.click(screen.getByTestId('fact-next'));

		// Nothing written, and it still moved on: a missing fact is the case the engine was
		// built to degrade through, so the form must never block on one.
		await vi.waitFor(() => expect(screen.getByTestId('fact-slot-hometown')).toBeInTheDocument());
		expect(await db.facts.count()).toBe(0);
		expect(await db.outbox.count()).toBe(0);
	});

	it('FactForm keeps the typed value when a save fails', async () => {
		// The mirror write itself failing is the only way an answer can be refused offline —
		// the outbox has no network to fail against.
		vi.spyOn(db, 'transaction').mockRejectedValueOnce(new Error('no room'));
		mount(FactForm, { props: props({ slot: 'hometown' }) });

		const field = await typeInto('fact-input-hometown', 'Dayton');
		await fireEvent.blur(field);

		const status = await screen.findByTestId('fact-status');
		expect(status).toHaveAttribute('role', 'status');
		expect(status).toHaveTextContent(strings.facts.saveFailed);
		expect((screen.getByTestId('fact-input-hometown') as HTMLInputElement).value).toBe('Dayton');
	});

	it('FactForm adds multiple siblings', async () => {
		mount(FactForm, { props: props({ slot: 'siblings' }) });

		await typeInto('fact-input-siblings', 'Alan');
		await fireEvent.click(screen.getByTestId('fact-add-another'));
		await typeInto('fact-input-siblings', 'Ruth', 1);
		await fireEvent.click(screen.getByTestId('fact-add-another'));
		await typeInto('fact-input-siblings', 'Peggy', 2);
		await fireEvent.click(screen.getByTestId('fact-next'));

		await vi.waitFor(async () => expect(await db.facts.count()).toBe(3));
		const saved = await db.facts.toArray();
		expect(saved.every((fact) => fact.relation === 'sibling')).toBe(true);
		expect(saved.map((fact) => fact.name).sort()).toEqual(['Alan', 'Peggy', 'Ruth']);
	});

	it('FactForm does not mint a second fact when a blur is followed by Next', async () => {
		mount(FactForm, { props: props({ slot: 'hometown' }) });

		const field = await typeInto('fact-input-hometown', 'Dayton');
		// The ordinary way to leave a card. Unserialised, both saves would see no fact id yet.
		await fireEvent.blur(field);
		await fireEvent.click(screen.getByTestId('fact-next'));

		await vi.waitFor(() => expect(screen.getByTestId('fact-slot-spouse')).toBeInTheDocument());
		expect(await db.facts.count()).toBe(1);
	});

	it('FactForm shows no unsaved-changes dialog on navigate', async () => {
		const confirmed = vi.spyOn(window, 'confirm').mockReturnValue(true);
		const listened = vi.spyOn(window, 'addEventListener');
		const { unmount } = mount(FactForm, { props: props({ slot: 'hometown' }) });

		const field = await typeInto('fact-input-hometown', 'Dayton');
		await fireEvent.blur(field);
		await vi.waitFor(async () => expect(await db.facts.count()).toBe(1));

		unmount();

		expect(confirmed).not.toHaveBeenCalled();
		expect(listened.mock.calls.map(([event]) => event)).not.toContain('beforeunload');
		// UX-PRINCIPLES §9: the answer is already kept, which is what makes the dialog needless.
		expect((await db.facts.toArray())[0]).toMatchObject({ name: 'Dayton', role: 'hometown' });
	});

	it('FactForm refuses a year that cannot be right and stays on the card', async () => {
		mount(FactForm, { props: props() });

		const year = await typeInto('fact-input-birth', '19');
		await fireEvent.blur(year);
		await fireEvent.click(screen.getByTestId('fact-next'));

		expect(await screen.findByTestId('fact-status')).toHaveTextContent(strings.facts.yearNotRight);
		expect(screen.getByTestId('fact-slot-birth')).toBeInTheDocument();
		expect(await db.facts.count()).toBe(0);
	});

	it('FactForm corrects the existing fact instead of adding a second one', async () => {
		const existing = makeFact({ id: 'fact-town', name: 'Dayton', role: 'hometown', kind: 'place' });
		mount(FactForm, {
			props: props({ slot: 'hometown', facts: [{ ...existing, is_deleted: 0 }] })
		});

		const field = screen.getByTestId('fact-input-hometown') as HTMLInputElement;
		expect(field.value).toBe('Dayton');
		await fireEvent.input(field, { target: { value: 'Dayton, Ohio' } });
		await fireEvent.blur(field);

		await vi.waitFor(async () => expect(await db.facts.count()).toBe(1));
		expect((await db.facts.toArray())[0]).toMatchObject({ id: 'fact-town', name: 'Dayton, Ohio' });
	});

	it('clearing an existing fact writes nothing and leaves the mirror row exactly as it was', async () => {
		// Decision #3 in the handoff: FactForm never deletes. Clearing the box is not the same
		// gesture as the Steward's Remove, so blurring an emptied field must be a no-op, not a
		// write that erases the name. The row has to actually be in the mirror already (a real
		// second visit reads it from there), not just handed in as a prop, or "unchanged" would
		// be trivially true because there was never anything to change.
		const existing: MirrorFact = {
			...makeFact({ id: 'fact-town', name: 'Dayton', role: 'hometown', kind: 'place' }),
			is_deleted: 0
		};
		await db.facts.put(existing);
		mount(FactForm, { props: props({ slot: 'hometown', facts: [existing] }) });

		const field = screen.getByTestId('fact-input-hometown') as HTMLInputElement;
		await fireEvent.input(field, { target: { value: '' } });
		await fireEvent.blur(field);
		await fireEvent.click(screen.getByTestId('fact-next'));

		await vi.waitFor(() => expect(screen.getByTestId('fact-slot-spouse')).toBeInTheDocument());
		expect(await db.facts.count()).toBe(1);
		expect((await db.facts.toArray())[0]).toMatchObject({ id: 'fact-town', name: 'Dayton' });
	});

	it('a non-numeric keystroke into the year field never reaches the handler as text', async () => {
		// `type="number"` sanitizes its own `.value`: an invalid string collapses to "" rather
		// than being handed to `oninput` verbatim, so `Number(row.year)` can never actually see
		// "abc" through this control. That sanitizing is itself the guard worth locking in — an
		// empty year is a skip (§ every slot is skippable), not a failure.
		mount(FactForm, { props: props() });

		const year = await typeInto('fact-input-birth', 'abc');
		expect(year.value).toBe('');
		await fireEvent.blur(year);

		expect(screen.queryByTestId('fact-status')).toBeNull();
		expect(await db.facts.count()).toBe(0);
	});

	it('refuses a fractional year rather than storing a fraction of a year', async () => {
		// Unlike a non-numeric string, `type="number"` happily keeps a fractional value — `step`
		// only affects the native stepper/validity, not what `.value` will hold. Range alone
		// would let "1942.5" through, and `age_in` would then answer a question with a
		// fractional age in it.
		mount(FactForm, { props: props() });

		const year = await typeInto('fact-input-birth', '1942.5');
		expect(year.value).toBe('1942.5');
		await fireEvent.blur(year);

		expect(await screen.findByTestId('fact-status')).toHaveTextContent(strings.facts.yearNotRight);
		expect(await db.facts.count()).toBe(0);
		// The typed value stays put, as every refusal in this component does.
		expect((screen.getByTestId('fact-input-birth') as HTMLInputElement).value).toBe('1942.5');
	});

	it('saves a unicode name and a name at the edge of plausible length unchanged', async () => {
		mount(FactForm, { props: props({ slot: 'hometown' }) });

		const longName = 'A'.repeat(500);
		const field = await typeInto('fact-input-hometown', `Königsberg 王 ${longName}`);
		await fireEvent.blur(field);

		await vi.waitFor(async () => expect(await db.facts.count()).toBe(1));
		expect((await db.facts.toArray())[0]).toMatchObject({ name: `Königsberg 王 ${longName}` });
	});

	it('with no journalerName and no existing self fact, a birth year alone cannot save', async () => {
		// The handoff flags this exact combination as "worth probing": an unknown display name
		// (a session remembered before CachedAuth.display_name existed) plus a network that
		// cannot answer leaves the birth slot's name blank, so the year it is paired with can
		// never be written either — the elder sees the quiet failure line, not a crash.
		mount(FactForm, { props: props({ journalerName: '' }) });

		const year = await typeInto('fact-input-birth', '1942');
		await fireEvent.blur(year);

		expect(await screen.findByTestId('fact-status')).toHaveTextContent(strings.facts.saveFailed);
		expect(await db.facts.count()).toBe(0);
		expect(await db.outbox.count()).toBe(0);
	});
});

describe('finding your way through the cards', () => {
	it('FactForm reports progress in words', () => {
		mount(FactForm, { props: props({ slot: 'hometown' }) });

		// §6: a count anyone can read, not a bar to decode.
		expect(screen.getByTestId('fact-progress')).toHaveTextContent('Question 2 of 5');
	});

	it('shows one question at a time, and Back is dead on the first card', () => {
		mount(FactForm, { props: props() });

		expect(screen.getByTestId('fact-slot-birth')).toBeInTheDocument();
		expect(screen.queryByTestId('fact-slot-hometown')).toBeNull();
		expect(screen.getByTestId('fact-back')).toBeDisabled();
	});
});
