<script lang="ts">
	import { strings } from '#lib/strings.ts';
	import type { AskCandidate } from '#lib/tellings.ts';

	/**
	 * A separate component rather than a `PromptComposer` prop: `PromptComposer` is mounted by
	 * three screens (the Viewer's ask, the Steward's composer, the Journaler's Questions) and only
	 * two of them send one question to several Journalers.
	 *
	 * Renders nothing when there are no candidates, so a family with one journal never sees a
	 * choice it cannot use. The parent owns `selected`; this only reports the next array.
	 */

	let {
		candidates,
		selected,
		onchange,
		testId = 'also-ask'
	}: {
		candidates: readonly AskCandidate[];
		selected: readonly string[];
		onchange: (next: string[]) => void;
		testId?: string;
	} = $props();

	function toggle(journalId: string, on: boolean): void {
		onchange(
			candidates
				.map((c) => c.journalId)
				.filter((id) => (id === journalId ? on : selected.includes(id)))
		);
	}
</script>

{#if candidates.length > 0}
	<fieldset class="mt-4 flex flex-col gap-1" data-testid={testId}>
		<legend class="text-lg">{strings.tellings.alsoAskHeading}</legend>
		{#each candidates as candidate (candidate.journalId)}
			<label class="flex min-h-touch items-start gap-3">
				<input
					type="checkbox"
					checked={selected.includes(candidate.journalId)}
					onchange={(event) => toggle(candidate.journalId, event.currentTarget.checked)}
					data-testid={`${testId}-${candidate.journalId}`}
				/>
				<span>{strings.tellings.alsoAskOption(candidate.name)}</span>
			</label>
		{/each}
		<p class="text-neutral-600">{strings.tellings.alsoAskHint}</p>
	</fieldset>
{/if}
