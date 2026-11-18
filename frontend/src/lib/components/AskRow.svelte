<script lang="ts">
	import { resolve } from '$app/paths';
	import PromptComposer from '#lib/components/PromptComposer.svelte';
	import { strings } from '#lib/strings.ts';
	import { askStatusLabel, canChangeAsk, type AskListItem } from '#lib/viewer/asks.ts';

	/**
	 * One row in "Questions you have asked": the text, its status, and — while it waits — the
	 * controls to reword or remove it. Its own component so the page's `+page.svelte` stays
	 * small, and because the edit box and the two secondary buttons need local state (`editing`)
	 * the page has no reason to hold.
	 */

	let {
		item,
		onchange,
		onremove
	}: {
		item: AskListItem;
		onchange: (text: string) => Promise<unknown>;
		onremove: () => Promise<unknown>;
	} = $props();

	let editing = $state(false);
	// If an answer lands while the box is open (the page's engine subscription re-merges), the
	// box closes and the row reads "answered" — the server would refuse the save anyway.
	const open = $derived(editing && canChangeAsk(item));

	async function save(text: string): Promise<void> {
		await onchange(text);
		editing = false;
	}
</script>

<li class="rounded-2xl border border-neutral-300 p-4" data-testid="ask-row">
	<p class="text-lg leading-relaxed" data-testid="ask-row-text">
		{item.prompt.rendered_text}
	</p>
	<p class="mt-1 text-neutral-600" data-testid="ask-row-status">
		{askStatusLabel(item.status, item.journalerName)}
	</p>
	<!-- Only an `answered` status carries an entry id, and only the server can produce one. An
		 answer written privately stays link-less forever, and the asker is never told an entry
		 exists. -->
	{#if item.status.kind === 'answered'}
		<a
			class="mt-2 inline-flex min-h-touch items-center underline"
			href={resolve('/(viewer)/read/[id]', { id: item.status.entryId })}
			data-testid="ask-row-open"
		>
			{strings.viewer.askOpenAnswer}
		</a>
	{/if}

	{#if canChangeAsk(item) && !open}
		<button
			class="mt-3 min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
			data-testid="ask-row-change"
			onclick={() => (editing = true)}
		>
			{strings.viewer.askChange}
		</button>
	{/if}

	{#if open}
		<div class="mt-3">
			<PromptComposer
				onsubmit={save}
				context={null}
				initialText={item.prompt.template_text}
				label={strings.viewer.askChangeLabel}
				submitLabel={strings.viewer.askChangeSave}
				primary={false}
				testId="ask-row-edit"
			/>
			<button
				class="mt-3 min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
				data-testid="ask-row-keep"
				onclick={() => (editing = false)}
			>
				{strings.viewer.askChangeKeep}
			</button>
		</div>

		<div class="mt-6 border-t border-neutral-300 pt-4">
			<button
				class="mt-3 min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
				data-testid="ask-row-remove"
				onclick={() => void onremove()}
			>
				{strings.viewer.askRemove}
			</button>
		</div>
	{/if}
</li>
