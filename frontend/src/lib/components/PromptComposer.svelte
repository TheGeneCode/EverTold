<script lang="ts">
	import { strings } from '$lib/strings';

	/**
	 * One input, two very different callers.
	 *
	 * The Journaler's "My questions" screen wires `onsubmit` to `sync/prompts.ts composePrompt`
	 * (offline-capable, mirror + outbox); the Steward's admin screen wires it to
	 * `api/adminPrompts.ts composeJournalPrompt` (online REST, because the sync push path is
	 * journaler-only). The component knows about neither — it collects words and hands them
	 * over, which is why the split does not leak into two near-identical forms.
	 */

	let {
		onsubmit,
		label = strings.prompts.composeLabel,
		placeholder = strings.prompts.composePlaceholder,
		submitLabel = strings.prompts.composeSubmit,
		testId = 'prompt-composer'
	}: {
		onsubmit: (text: string) => Promise<unknown> | unknown;
		label?: string;
		placeholder?: string;
		submitLabel?: string;
		testId?: string;
	} = $props();

	// Matches `PromptComposeIn.text` on the server, so a question that types fine here cannot
	// be refused as too long after the fact.
	const MAX_LENGTH = 280;

	let text = $state('');
	let busy = $state(false);
	let failed = $state('');

	const canSubmit = $derived(text.trim().length > 0 && !busy);

	async function submit(event: SubmitEvent): Promise<void> {
		event.preventDefault();
		const trimmed = text.trim();
		if (trimmed === '' || busy) return;
		busy = true;
		failed = '';
		try {
			await onsubmit(trimmed);
			// Cleared only once the caller has accepted it. Blanking the field on a failure
			// would throw away the words that were just typed — the one thing this app must
			// never do (CLAUDE.md: a local unsynced draft must never be silently lost).
			text = '';
		} catch {
			failed = strings.prompts.composeFailed;
		} finally {
			busy = false;
		}
	}
</script>

<form class="flex flex-col gap-3" onsubmit={submit} data-testid={testId}>
	<label class="flex flex-col gap-2">
		<span class="text-lg">{label}</span>
		<textarea
			class="min-h-touch-lg rounded-xl border border-neutral-400 p-3 text-lg"
			rows="3"
			maxlength={MAX_LENGTH}
			bind:value={text}
			{placeholder}
			data-testid={`${testId}-text`}></textarea>
	</label>

	<button
		type="submit"
		class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
		disabled={!canSubmit}
		data-testid={`${testId}-submit`}
	>
		{busy ? strings.prompts.composeWorking : submitLabel}
	</button>

	{#if failed}
		<!-- UX-PRINCIPLES §13: a quiet status line, never a dialog, and the text stays put. -->
		<p role="status" data-testid={`${testId}-error`}>{failed}</p>
	{/if}
</form>
