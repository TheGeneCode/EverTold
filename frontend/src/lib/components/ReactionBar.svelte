<script lang="ts">
	import { isEmoji } from '#lib/reactions/emoji.ts';
	import { DEFAULTS, PALETTE } from '#lib/reactions/palette.ts';
	import { strings } from '#lib/strings.ts';
	import { engine } from '#lib/sync/engine.ts';
	import { myEmoji, toggleReaction } from '#lib/sync/reactions.ts';

	/**
	 * The reaction row under a shared memory: five worded defaults, a "More…" disclosure over a
	 * bundled palette, and a free-entry field validated client-side by `isEmoji` (UX only —
	 * `reactions/service.py::is_emoji` is the real gate).
	 *
	 * Every write is optimistic and queued: `toggleReaction` has already written the mirror and
	 * enqueued the op before this resolves, so "offline" is never shown as a failure here — only
	 * a genuine rejection is.
	 */

	let { entryId, personId, writerName }: { entryId: string; personId: string; writerName: string } =
		$props();

	let mine = $state<string[]>([]);
	let open = $state(false);
	let other = $state('');
	let error = $state('');

	// Constant border *weight* across both states: a press must never move the row it is in.
	// Colour is not the only cue — the sentence list directly above this bar says "You sent a
	// heart ❤️" in words, which is the channel that survives a colour-blind reader, a monochrome
	// display, and an elder who is simply not looking closely (§8, §13).
	const pressedClass = 'border-neutral-900 bg-neutral-200 font-semibold';
	const restClass = 'border-neutral-400';

	// The initial-load effect and the `engine.subscribe` refresh can both have a `myEmoji` call
	// in flight at once, and nothing guarantees they settle in the order they were issued. A
	// token per call, applied only by whichever call is still the latest when it resolves,
	// stops a slow, now-stale response from overwriting a faster one that landed after it.
	let refreshToken = 0;

	async function refresh(): Promise<void> {
		const token = ++refreshToken;
		const rows = await myEmoji(entryId, personId);
		if (token === refreshToken) mine = rows;
	}

	$effect(() => {
		void refresh();
	});

	// A reaction sent from another device must appear here without a reload — same pattern as
	// `(journaler)/+layout.svelte`'s own `engine.subscribe` refresh.
	$effect(() => engine.subscribe(() => void refresh()));

	async function send(emoji: string): Promise<void> {
		error = '';
		try {
			const row = await toggleReaction(entryId, personId, emoji);
			mine =
				row.is_deleted === 1
					? mine.filter((existing) => existing !== row.emoji)
					: mine.includes(row.emoji)
						? mine
						: [...mine, row.emoji];
		} catch {
			error = strings.reactions.failed;
		}
	}

	async function submitOther(event: SubmitEvent): Promise<void> {
		event.preventDefault();
		if (!isEmoji(other)) {
			error = strings.reactions.otherInvalid;
			return;
		}
		await send(other);
		other = '';
		open = false;
	}
</script>

<section
	class="no-print mt-6"
	aria-label={strings.reactions.barLabel(writerName)}
	data-testid="reaction-bar"
>
	<div class="flex flex-wrap gap-2">
		{#each DEFAULTS as d, i (d.emoji)}
			{const pressed = $derived(mine.includes(d.emoji))}
			<button
				type="button"
				class={`flex min-h-touch-lg min-w-touch-lg items-center justify-center rounded-xl border-2 text-3xl ${pressed ? pressedClass : restClass}`}
				aria-pressed={pressed}
				aria-label={pressed ? strings.reactions.sent(d.label) : strings.reactions.send(d.label)}
				onclick={() => send(d.emoji)}
				data-testid={`reaction-${i}`}
			>
				{d.emoji}
			</button>
		{/each}
		<button
			type="button"
			class="flex min-h-touch-lg min-w-touch-lg items-center justify-center rounded-xl border border-neutral-400 text-lg"
			onclick={() => (open = !open)}
			data-testid="reaction-more"
		>
			{strings.reactions.more}
		</button>
	</div>

	{#if open}
		<div class="mt-3" data-testid="reaction-palette">
			<p class="text-lg">{strings.reactions.moreHeading}</p>
			<div class="mt-2 flex flex-wrap gap-2">
				{#each PALETTE as emoji (emoji)}
					{const pressed = $derived(mine.includes(emoji))}
					<button
						type="button"
						class={`flex min-h-touch min-w-touch items-center justify-center rounded-xl border-2 text-3xl ${pressed ? pressedClass : restClass}`}
						aria-pressed={pressed}
						aria-label={pressed ? strings.reactions.sent(emoji) : strings.reactions.send(emoji)}
						onclick={() => send(emoji)}
						data-testid={`reaction-palette-${emoji}`}
					>
						{emoji}
					</button>
				{/each}
			</div>

			<form class="mt-3 flex flex-col gap-2" onsubmit={submitOther}>
				<label class="flex flex-col gap-1">
					<span class="text-lg">{strings.reactions.otherLabel}</span>
					<input
						type="text"
						class="min-h-touch rounded-xl border border-neutral-400 p-3 text-2xl"
						placeholder={strings.reactions.otherPlaceholder}
						bind:value={other}
						data-testid="reaction-other-input"
					/>
				</label>
				<button
					type="submit"
					class="min-h-touch rounded-xl bg-neutral-800 text-lg text-white"
					data-testid="reaction-other-submit"
				>
					{strings.reactions.otherSubmit}
				</button>
			</form>
		</div>
	{/if}

	{#if error}
		<p class="mt-2" role="status" data-testid="reaction-error">{error}</p>
	{/if}
</section>
