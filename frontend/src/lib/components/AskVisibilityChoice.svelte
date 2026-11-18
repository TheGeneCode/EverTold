<script lang="ts">
	import type { PromptVisibility } from '#lib/api/prompts.ts';
	import { askVisibilityOptions } from '#lib/viewer/askVisibility.ts';
	import { strings } from '#lib/strings.ts';

	/**
	 * A separate component rather than a `PromptComposer` prop: `PromptComposer` is also
	 * mounted by the Journaler's Questions screen and the Steward's admin screen, and neither
	 * of those is choosing an audience.
	 */

	let {
		value,
		journalerName,
		onchange
	}: {
		value: PromptVisibility;
		journalerName: string;
		onchange: (next: PromptVisibility) => void;
	} = $props();

	const options = $derived(askVisibilityOptions(journalerName));
</script>

<fieldset class="mt-4 flex flex-col gap-1" data-testid="ask-visibility">
	<legend class="text-lg">{strings.viewer.askWhoHeading}</legend>
	{#each options as option (option.value)}
		<label class="flex min-h-touch items-start gap-3">
			<input
				type="radio"
				name="ask-visibility"
				checked={option.value === value}
				onchange={() => onchange(option.value)}
				data-testid={`ask-visibility-${option.value}`}
			/>
			<span>
				{option.label}
				<span class="block text-neutral-600">{option.hint}</span>
			</span>
		</label>
	{/each}
</fieldset>
