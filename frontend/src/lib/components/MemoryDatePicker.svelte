<script lang="ts">
	import { untrack } from 'svelte';
	import type { OccurredPrecision } from '#lib/api/entries.ts';
	import { eraShortcuts } from '#lib/journaler/eras.ts';
	import {
		UNDATED,
		parseYear,
		yearEnd,
		yearStart,
		type MemoryDate
	} from '#lib/journaler/fields.ts';
	import { strings } from '#lib/strings.ts';

	let {
		precision = 'unknown',
		start = null,
		end = null,
		eraLabel = null,
		birthYear = null,
		onchange
	}: {
		precision?: OccurredPrecision;
		start?: string | null;
		end?: string | null;
		eraLabel?: string | null;
		/** Phase 7 wires the real value from the life-facts API; callers pass null until then. */
		birthYear?: number | null;
		onchange: (value: MemoryDate) => void;
	} = $props();

	// Seeded from the props once, deliberately — the parent owns the saved value, but the
	// half-finished text in these inputs is this component's business. Echoing every keystroke
	// back through the parent would make a partially typed year round-trip as a saved date.
	// `untrack` states that intent: this is a snapshot, not a subscription.
	const seed = untrack(() => ({ precision, start, end, eraLabel }));

	let mode = $state<OccurredPrecision>(seed.precision);
	let day = $state(seed.precision === 'exact' ? (seed.start ?? '') : '');
	let yearText = $state(seed.precision === 'year' && seed.start ? seed.start.slice(0, 4) : '');
	let fromText = $state(seed.precision === 'range' && seed.start ? seed.start.slice(0, 4) : '');
	let toText = $state(seed.precision === 'range' && seed.end ? seed.end.slice(0, 4) : '');
	let chosenEra = $state(seed.precision === 'era' ? seed.eraLabel : null);

	const eras = $derived(eraShortcuts(birthYear, new Date()));

	/**
	 * Every emit rebuilds all four columns from scratch, which is what guarantees `era_label` is
	 * cleared by any mode that is not `era` — a stale label surviving a mode switch would caption
	 * a memory with a period it no longer claims.
	 */
	function emit(value: MemoryDate): void {
		onchange(value);
	}

	function chooseMode(next: OccurredPrecision): void {
		mode = next;
		if (next !== 'era') chosenEra = null;
		// Emit the precision immediately even when the mode's inputs are still empty. Recording
		// "this is a year, I have not said which" is a legitimate state, and waiting would make
		// the choice feel unregistered (UX-PRINCIPLES §11: nothing is ever pending on a button).
		emit(currentValue());
	}

	function currentValue(): MemoryDate {
		switch (mode) {
			case 'exact':
				return {
					occurred_precision: 'exact',
					occurred_start: day === '' ? null : day,
					occurred_end: null,
					era_label: null
				};
			case 'year': {
				const year = parseYear(yearText);
				return {
					occurred_precision: 'year',
					occurred_start: year === null ? null : yearStart(year),
					occurred_end: year === null ? null : yearEnd(year),
					era_label: null
				};
			}
			case 'range': {
				const from = parseYear(fromText);
				const to = parseYear(toText);
				if (from === null || to === null) {
					return {
						occurred_precision: 'range',
						occurred_start: null,
						occurred_end: null,
						era_label: null
					};
				}
				// Forgive rather than confront (UX-PRINCIPLES §12): "1975 to 1968" means the same
				// span to the person typing it, so swap instead of showing an error.
				const [low, high] = from <= to ? [from, to] : [to, from];
				return {
					occurred_precision: 'range',
					occurred_start: yearStart(low),
					occurred_end: yearEnd(high),
					era_label: null
				};
			}
			case 'era': {
				const era = eras.find((candidate) => candidate.label === chosenEra);
				if (!era) {
					return {
						occurred_precision: 'era',
						occurred_start: null,
						occurred_end: null,
						era_label: null
					};
				}
				return {
					occurred_precision: 'era',
					occurred_start: yearStart(era.startYear),
					occurred_end: yearEnd(era.endYear),
					era_label: era.label
				};
			}
			default:
				return { ...UNDATED };
		}
	}

	/** Input handlers emit only when the value parses, so a half-typed year saves nothing. */
	function onDayInput(): void {
		emit(currentValue());
	}

	function onYearInput(next: string): void {
		yearText = next;
		if (parseYear(yearText) === null) return;
		emit(currentValue());
	}

	function onRangeInput(field: 'from' | 'to', next: string): void {
		if (field === 'from') fromText = next;
		else toText = next;
		if (parseYear(fromText) === null || parseYear(toText) === null) return;
		emit(currentValue());
	}

	function chooseEra(label: string): void {
		chosenEra = label;
		emit(currentValue());
	}

	const summary = $derived.by(() => {
		const value = currentValue();
		if (value.occurred_precision === 'era' && value.era_label)
			return strings.memoryDate.summaryEra(value.era_label);
		if (value.occurred_start === null) return strings.memoryDate.summaryUnknown;
		if (value.occurred_precision === 'exact')
			return strings.memoryDate.summaryExact(value.occurred_start);
		const from = Number(value.occurred_start.slice(0, 4));
		const to = value.occurred_end === null ? from : Number(value.occurred_end.slice(0, 4));
		return from === to
			? strings.memoryDate.summaryYear(from)
			: strings.memoryDate.summaryRange(from, to);
	});

	const MODES: ReadonlyArray<{ value: OccurredPrecision; label: string }> = [
		{ value: 'unknown', label: strings.memoryDate.unknown },
		{ value: 'exact', label: strings.memoryDate.exact },
		{ value: 'year', label: strings.memoryDate.year },
		{ value: 'range', label: strings.memoryDate.range },
		{ value: 'era', label: strings.memoryDate.era }
	];
</script>

<!-- Radios rather than a dropdown: the current answer has to be readable without opening
	 anything, and every option is a full-size target (UX-PRINCIPLES §4). -->
<fieldset class="mt-8 rounded-xl border border-neutral-300 p-4" data-testid="memory-date">
	<legend class="px-1 text-lg font-semibold">{strings.memoryDate.heading}</legend>
	<p class="text-neutral-600">{strings.memoryDate.explain}</p>
	<p class="mt-2 font-semibold" data-testid="memory-date-summary">{summary}</p>

	<div class="mt-3 flex flex-col gap-1">
		{#each MODES as option (option.value)}
			<label class="flex min-h-touch items-center gap-3">
				<input
					type="radio"
					name="memory-date-mode"
					checked={mode === option.value}
					onchange={() => chooseMode(option.value)}
					data-testid={`memory-date-mode-${option.value}`}
				/>
				<span>{option.label}</span>
			</label>
		{/each}
	</div>

	{#if mode === 'exact'}
		<label class="mt-4 flex flex-col gap-1">
			<span>{strings.memoryDate.dayLabel}</span>
			<!-- text-lg keeps every field at or above 16px; anything smaller makes iOS Safari zoom
				 the viewport on focus and the writer loses their place. -->
			<input
				type="date"
				class="min-h-touch rounded-xl border border-neutral-400 px-3 text-lg"
				bind:value={day}
				onchange={onDayInput}
				data-testid="memory-date-day"
			/>
		</label>
	{:else if mode === 'year'}
		<label class="mt-4 flex flex-col gap-1">
			<span>{strings.memoryDate.yearLabel}</span>
			<!-- Deliberately not `bind:value`: Svelte coerces a bound number input to `number | null`,
				 which loses the raw text and with it the "still being typed" state parseYear needs. -->
			<input
				type="number"
				inputmode="numeric"
				class="min-h-touch rounded-xl border border-neutral-400 px-3 text-lg"
				value={yearText}
				oninput={(event) => onYearInput(event.currentTarget.value)}
				data-testid="memory-date-year"
			/>
		</label>
	{:else if mode === 'range'}
		<div class="mt-4 flex flex-wrap gap-4">
			<label class="flex flex-col gap-1">
				<span>{strings.memoryDate.fromLabel}</span>
				<input
					type="number"
					inputmode="numeric"
					class="min-h-touch rounded-xl border border-neutral-400 px-3 text-lg"
					value={fromText}
					oninput={(event) => onRangeInput('from', event.currentTarget.value)}
					data-testid="memory-date-from"
				/>
			</label>
			<label class="flex flex-col gap-1">
				<span>{strings.memoryDate.toLabel}</span>
				<input
					type="number"
					inputmode="numeric"
					class="min-h-touch rounded-xl border border-neutral-400 px-3 text-lg"
					value={toText}
					oninput={(event) => onRangeInput('to', event.currentTarget.value)}
					data-testid="memory-date-to"
				/>
			</label>
		</div>
	{:else if mode === 'era'}
		<div class="mt-4">
			<p id="memory-date-era-label">{strings.memoryDate.eraLabel}</p>
			<div class="mt-2 flex flex-wrap gap-2" role="group" aria-labelledby="memory-date-era-label">
				{#each eras as era (era.label)}
					<button
						type="button"
						class={[
							'min-h-touch rounded-xl border px-4 text-lg aria-pressed:border-neutral-800 aria-pressed:bg-neutral-800 aria-pressed:text-white',
							chosenEra !== era.label && 'border-neutral-400'
						]}
						aria-pressed={chosenEra === era.label}
						onclick={() => chooseEra(era.label)}
						data-testid="memory-date-era-option"
					>
						{era.label}
					</button>
				{/each}
			</div>
		</div>
	{/if}
</fieldset>
