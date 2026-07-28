<script lang="ts">
	import { page } from '$app/state';
	import EntryEditor from '$lib/components/EntryEditor.svelte';
	import { ownJournalId } from '$lib/journaler/ownJournal';
	import { getPrompt } from '$lib/sync/prompts';
	import { strings } from '$lib/strings';

	let journalId = $state<string | null>(null);
	let failed = $state(false);
	let promptText = $state<string | null>(null);

	// `|| null` (not `??`), deliberately: a bare `?prompt=` with no value parses as `''`, which
	// is not "absent" but must behave like it — an empty id would otherwise reach `createEntry`
	// and `markAnswered` as a real-looking value instead of "no prompt linked".
	const answeredPromptId = $derived(page.url.searchParams.get('prompt') || null);

	$effect(() => {
		// Cache first, so Write opens with no connection — the one screen an elder is most
		// likely to reach for in airplane mode.
		ownJournalId()
			.then((id) => {
				if (id === null) failed = true;
				else journalId = id;
			})
			.catch(() => (failed = true));
	});

	$effect(() => {
		const id = answeredPromptId;
		if (id === null) {
			promptText = null;
			return;
		}
		// Mirror-only, same as every other prompt read (sync/prompts.ts): a miss here just
		// means today's plain Write, never a dialog.
		getPrompt(id)
			.then((prompt) => (promptText = prompt?.rendered_text ?? null))
			.catch(() => (promptText = null));
	});
</script>

<svelte:head><title>{strings.titles.write}</title></svelte:head>

{#if journalId}
	<h1 class="mt-4 text-2xl font-semibold">{strings.journaler.tabWrite}</h1>
	<EntryEditor entry={null} {journalId} {answeredPromptId} {promptText} />
{:else if failed}
	<p class="mt-4" data-testid="write-error">{strings.errors.offline}</p>
{:else}
	<p class="mt-4" data-testid="write-loading">{strings.errors.loading}</p>
{/if}
