<script lang="ts">
	import { collectionOf, type FactContext } from '#lib/prompts/facts.ts';
	import { joinLabels, relationLabel } from '#lib/prompts/labels.ts';
	import { strings } from '#lib/strings.ts';

	/**
	 * A row of chips that drop a template variable into the question being written.
	 *
	 * Every chip says what it *does* in the writer's words ("their age in a year…"), never the
	 * token it inserts — `{age_in(1972)}` is grammar the composer's live preview immediately
	 * turns back into a sentence, so the writer sees the result rather than the machinery.
	 *
	 * Collection chips are **hidden, not disabled**, when the journal has nobody in that group.
	 * Offering a button that can only produce an error is exactly the trap UX-PRINCIPLES §7
	 * warns about; the quiet line underneath says what is missing instead.
	 */

	let {
		onInsert,
		context,
		voice = 'other',
		testId = 'variable-helper'
	}: {
		onInsert: (token: string) => void;
		context: FactContext;
		voice?: 'self' | 'other';
		testId?: string;
	} = $props();

	interface Chip {
		readonly label: string;
		/** What lands in the box. The year and age are placeholders the writer edits. */
		readonly token: string;
	}

	// {name} is deliberately not offered here: the reader is always the person it would name
	// ("What was Margaret's first job?" handed to Margaret), unlike the other chips, which put
	// someone else into the sentence. The token itself still resolves for hand-typed or
	// already-written templates -- see strings.prompts.variableNames.name.
	const SCALAR_CHIPS = $derived<readonly Chip[]>([
		{
			label:
				voice === 'self' ? strings.prompts.variableHometownSelf : strings.prompts.variableHometown,
			token: '{hometown}'
		},
		{
			label: voice === 'self' ? strings.prompts.variableSpouseSelf : strings.prompts.variableSpouse,
			token: '{spouse}'
		},
		{
			label: voice === 'self' ? strings.prompts.variableAgeInSelf : strings.prompts.variableAgeIn,
			token: '{age_in(1972)}'
		},
		{
			label:
				voice === 'self'
					? strings.prompts.variableYearWhenAgeSelf
					: strings.prompts.variableYearWhenAge,
			token: '{year_when_age(30)}'
		}
	]);

	// Only the two relations a family reliably has words for. `parent`, `friend`, `pet` and
	// `other` fan out perfectly well from a typed template — they are simply not worth a chip
	// each on a screen that must stay scannable.
	const COLLECTION_CHIPS = $derived<readonly { relation: string; label: string; token: string }[]>([
		{
			relation: 'child',
			label:
				voice === 'self'
					? strings.prompts.variableEachChildSelf
					: strings.prompts.variableEachChild,
			token: '{each child}'
		},
		{
			relation: 'sibling',
			label:
				voice === 'self'
					? strings.prompts.variableEachSiblingSelf
					: strings.prompts.variableEachSibling,
			token: '{each sibling}'
		}
	]);

	const available = $derived(
		COLLECTION_CHIPS.filter((chip) => collectionOf(context, chip.relation).length > 0)
	);
	const emptyGroups = $derived(
		COLLECTION_CHIPS.filter((chip) => collectionOf(context, chip.relation).length === 0).map(
			(chip) => relationLabel(chip.relation)
		)
	);
</script>

<div class="flex flex-col gap-2" data-testid={testId}>
	<p class="text-neutral-700">
		{voice === 'self'
			? strings.prompts.variableHelperTitleSelf
			: strings.prompts.variableHelperTitle}
	</p>

	<!-- Generous gaps (§4): a tremor must not turn one chip into its neighbour. -->
	<div class="flex flex-wrap gap-3">
		{#each SCALAR_CHIPS as chip (chip.token)}
			<button
				type="button"
				class="min-h-touch rounded-xl border border-neutral-400 px-4"
				onclick={() => onInsert(chip.token)}
				data-testid={`${testId}-chip`}
			>
				{chip.label}
			</button>
		{/each}
		{#each available as chip (chip.token)}
			<button
				type="button"
				class="min-h-touch rounded-xl border border-neutral-400 px-4"
				onclick={() => onInsert(chip.token)}
				data-testid={`${testId}-chip`}
			>
				{chip.label}
			</button>
		{/each}
	</div>

	{#if emptyGroups.length > 0}
		<p class="text-neutral-600" data-testid={`${testId}-missing`}>
			{strings.prompts.variableHelperMissing(joinLabels(emptyGroups))}
		</p>
	{/if}
</div>
