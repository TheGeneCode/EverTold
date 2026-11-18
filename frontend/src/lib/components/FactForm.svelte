<script lang="ts">
	import type { LifeFact, LifeFactInput } from '#lib/api/facts.ts';
	import { factsForSlot, SLOTS, type SlotDef, type SlotId } from '#lib/journaler/factSlots.ts';
	import { isPlausibleBirthYear, MIN_PLAUSIBLE_YEAR } from '#lib/prompts/agemath.ts';
	import type { MirrorFact } from '#lib/sync/db.ts';
	import { saveFact } from '#lib/sync/facts.ts';
	import { strings } from '#lib/strings.ts';

	/**
	 * The guided "About you" form: one question on screen at a time, and nothing to press to
	 * keep an answer.
	 *
	 * Every answer autosaves on blur and on Next through `#lib/sync/facts.ts`, which writes the
	 * mirror and the outbox before any network call — so an elder who closes the app half way
	 * through loses nothing, and there is no unsaved-changes dialog to dismiss
	 * (UX-PRINCIPLES §5, §9). Every slot is skippable: missing facts are the case the template
	 * engine was built to degrade through, so the form must never block on one.
	 *
	 * The slot sequence is data (`#lib/journaler/factSlots`), not markup, because the `/about`
	 * read-back list has to name the very same five things.
	 */

	let {
		journalId,
		facts,
		journalerName = '',
		slot = $bindable<SlotId>('birth'),
		onSaved,
		testId = 'fact-form'
	}: {
		journalId: string;
		facts: readonly MirrorFact[];
		/**
		 * The Journaler's display name. The `self` fact is written under it, because `{name}`
		 * has to resolve to what their family calls them — and asking an elder to type their
		 * own name would be both an insult and a typo risk.
		 */
		journalerName?: string;
		/** Which card is showing. Bindable so the read-back list's "Change" can jump here. */
		slot?: SlotId;
		/** Fired after each successful write, so the page can re-read the mirror. */
		onSaved?: () => void;
		testId?: string;
	} = $props();

	interface Row {
		factId: string | null;
		name: string;
		year: string;
		/** What is already recorded. An unchanged Next writes nothing rather than burning a rev. */
		savedName: string;
		savedYear: string;
	}

	function emptyRow(): Row {
		return { factId: null, name: '', year: '', savedName: '', savedYear: '' };
	}

	function toRow(fact: LifeFact): Row {
		const year = fact.birth_year === null ? '' : String(fact.birth_year);
		return { factId: fact.id, name: fact.name, year, savedName: fact.name, savedYear: year };
	}

	function seedSlot(definition: SlotDef, source: readonly MirrorFact[]): Row[] {
		const own = factsForSlot(definition, source).map(toRow);
		if (own.length === 0) return [emptyRow()];
		// A singleton slot corrects its one holder; a repeating one lists what is there and
		// grows by "Add another" rather than by a row of empty boxes nobody asked for.
		return definition.repeating ? own : [own[0]!];
	}

	function seedAll(source: readonly MirrorFact[]): Record<SlotId, Row[]> {
		return Object.fromEntries(
			SLOTS.map((definition) => [definition.id, seedSlot(definition, source)])
		) as Record<SlotId, Row[]>;
	}

	function noneTouched(): Record<SlotId, boolean> {
		return Object.fromEntries(SLOTS.map((definition) => [definition.id, false])) as Record<
			SlotId,
			boolean
		>;
	}

	// Seeded from the facts that were there at mount so the first paint already shows them; the
	// effect below is what keeps them current afterwards.
	// svelte-ignore state_referenced_locally
	let rows = $state<Record<SlotId, Row[]>>(seedAll(facts));
	let touched = $state<Record<SlotId, boolean>>(noneTouched());
	let status = $state('');

	const current = $derived(SLOTS.find((definition) => definition.id === slot) ?? SLOTS[0]!);
	const stepNumber = $derived(SLOTS.findIndex((definition) => definition.id === current.id) + 1);
	const isLast = $derived(stepNumber === SLOTS.length);

	/**
	 * The name the `self` fact carries: what is already recorded, else who the app says we are.
	 */
	const selfName = $derived(factsForSlot(SLOTS[0]!, facts)[0]?.name ?? journalerName.trim());

	/**
	 * Adopt a fresh mirror read — but never over a card the elder has typed into.
	 *
	 * A background sync can land facts with no tap from the writer, and the screen has to
	 * correct itself for that. It must not do so by taking words out of a box mid-sentence, so
	 * a slot stays the elder's the moment they touch it: `touched` is set on input and is
	 * deliberately never cleared. They are the only writer of their own facts, and the cost of
	 * being wrong here is a lost answer.
	 */
	$effect(() => {
		const next = seedAll(facts);
		for (const definition of SLOTS) {
			if (!touched[definition.id]) rows[definition.id] = next[definition.id]!;
		}
	});

	/**
	 * One save at a time. A blur immediately followed by Next is the ordinary way to leave a
	 * card, and unserialised those two would both see `factId === null` and mint two facts.
	 */
	let queue: Promise<unknown> = Promise.resolve();

	function enqueue(work: () => Promise<boolean>): Promise<boolean> {
		const run = queue.then(work);
		queue = run.catch(() => undefined);
		return run;
	}

	async function persist(definition: SlotDef, row: Row): Promise<boolean> {
		const name = definition.asksName ? row.name.trim() : selfName;
		const year = row.year.trim();

		// Skippable by design. Clearing a field never removes anything either: taking a person
		// out of the journal is the Steward's action, with the confirm step that deserves.
		if (definition.asksName ? row.name.trim() === '' : year === '') return true;
		if (name === '') {
			status = strings.facts.saveFailed;
			return false;
		}
		// A year is a whole number. `type="number"` accepts "1942.5" and `Number` parses it
		// happily, and a fractional year would reach `age_in` and come back with a fraction of
		// an age in a question somebody has to read out loud.
		if (year !== '' && !(Number.isInteger(Number(year)) && isPlausibleBirthYear(Number(year)))) {
			status = strings.facts.yearNotRight;
			return false;
		}
		if (row.factId !== null && name === row.savedName && year === row.savedYear) return true;

		const input: LifeFactInput = {
			kind: definition.kind,
			name,
			role: definition.role,
			relation: definition.relation,
			birth_year: year === '' ? null : Number(year)
		};

		try {
			const saved = await saveFact(journalId, input, row.factId ?? undefined);
			row.factId = saved.id;
			row.savedName = name;
			row.savedYear = year;
			status = strings.facts.saved;
			onSaved?.();
			return true;
		} catch {
			// §13: a quiet line, never a dialog, and the typed words stay exactly where they
			// are. The outbox is already retrying, so the copy does not ask for anything.
			status = strings.facts.saveFailed;
			return false;
		}
	}

	async function saveSlot(definition: SlotDef): Promise<boolean> {
		let ok = true;
		// Sequential rather than `Promise.all`: `saveFact` serialises on one IndexedDB store
		// anyway, and a half-applied row order is harder to reason about than a stopped one.
		for (const row of rows[definition.id]) {
			if (!(await persist(definition, row))) ok = false;
		}
		return ok;
	}

	function saveCurrent(): void {
		void enqueue(() => saveSlot(current));
	}

	async function next(): Promise<void> {
		const ok = await enqueue(() => saveSlot(current));
		// A refusal here is only ever a year that cannot be right. Moving on would leave it
		// looking accepted, so the card stays put with the value and the reason on screen.
		if (!ok) return;
		const at = SLOTS.findIndex((definition) => definition.id === current.id);
		if (at < SLOTS.length - 1) slot = SLOTS[at + 1]!.id;
	}

	function back(): void {
		// Back always goes back. Trapping an elder on a card because a year looks odd would be
		// the unsaved-changes dialog wearing a different hat.
		saveCurrent();
		const at = SLOTS.findIndex((definition) => definition.id === current.id);
		if (at > 0) slot = SLOTS[at - 1]!.id;
	}

	function addAnother(): void {
		touched[current.id] = true;
		rows[current.id] = [...rows[current.id], emptyRow()];
	}

	function setName(index: number, value: string): void {
		touched[current.id] = true;
		rows[current.id][index]!.name = value;
	}

	function setYear(index: number, value: string): void {
		touched[current.id] = true;
		rows[current.id][index]!.year = value;
	}
</script>

<section class="flex flex-col gap-5" data-testid={testId}>
	<!-- Words, not a bar (§6): "Question 2 of 5" needs no decoding. -->
	<p class="text-neutral-700" data-testid="fact-progress">
		{strings.facts.progress(stepNumber, SLOTS.length)}
	</p>

	<div class="flex flex-col gap-4" data-testid={`fact-slot-${current.id}`}>
		<h2 class="text-2xl leading-relaxed font-semibold">{current.question}</h2>
		<p class="text-neutral-600">{strings.facts.skipHint}</p>

		{#each rows[current.id] as row, index (index)}
			<div class="flex flex-col gap-3">
				{#if current.asksName}
					<label class="flex flex-col gap-2">
						<span class="text-lg">{current.nameLabel}</span>
						<input
							class="min-h-touch-lg rounded-xl border border-neutral-400 px-4 text-lg"
							type="text"
							autocomplete="off"
							value={row.name}
							oninput={(event) => setName(index, event.currentTarget.value)}
							onblur={saveCurrent}
							data-testid="fact-input-{current.id}"
						/>
					</label>
				{/if}

				{#if current.asksYear}
					<label class="flex flex-col gap-2">
						<span class="text-lg">
							{current.asksName ? strings.facts.yearLabel : current.nameLabel}
						</span>
						<!-- `inputmode="numeric"` brings up the number pad on a phone; the field is
							 still a full-size box that can be typed into, never a pair of spinner
							 arrows an unsteady hand cannot hit (§4). -->
						<input
							class="min-h-touch-lg rounded-xl border border-neutral-400 px-4 text-lg"
							type="number"
							inputmode="numeric"
							min={MIN_PLAUSIBLE_YEAR}
							max="3000"
							step="1"
							value={row.year}
							oninput={(event) => setYear(index, event.currentTarget.value)}
							onblur={saveCurrent}
							data-testid={current.asksName
								? `fact-year-${current.id}`
								: `fact-input-${current.id}`}
						/>
					</label>
				{/if}
			</div>
		{/each}

		{#if current.repeating}
			<button
				type="button"
				class="min-h-touch-lg rounded-xl border border-neutral-400 text-lg"
				onclick={addAnother}
				data-testid="fact-add-another"
			>
				{strings.facts.addAnother}
			</button>
		{/if}
	</div>

	{#if status}
		<!-- §13: quiet, factual, and never in the way of the answer it is about. -->
		<p role="status" class="text-neutral-700" data-testid="fact-status">{status}</p>
	{/if}

	<div class="flex gap-3">
		<button
			type="button"
			class="min-h-touch-lg flex-1 rounded-xl border border-neutral-400 text-lg disabled:opacity-40"
			onclick={back}
			disabled={stepNumber === 1}
			data-testid="fact-back"
		>
			{strings.facts.back}
		</button>
		<button
			type="button"
			class="min-h-touch-lg flex-1 rounded-xl bg-neutral-800 text-lg text-white"
			onclick={next}
			data-testid="fact-next"
		>
			{isLast ? strings.facts.finish : strings.facts.next}
		</button>
	</div>
</section>
