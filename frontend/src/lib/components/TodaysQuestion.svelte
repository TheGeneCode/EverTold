<script lang="ts">
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { drawPrompt } from '#lib/api/prompts.ts';
	import { promptAlsoAskedNote } from '#lib/journaler/promptDisplay.ts';
	import { db, type MirrorPrompt } from '#lib/sync/db.ts';
	import { engine } from '#lib/sync/engine.ts';
	import { putPrompt } from '#lib/sync/mirror.ts';
	import { getOffered, skipPrompt, snoozePrompt } from '#lib/sync/prompts.ts';
	import { isPending } from '#lib/sync/outbox.ts';
	import { strings } from '#lib/strings.ts';

	let { journalId }: { journalId: string } = $props();

	const SNOOZE_DAYS = 3;

	let prompt = $state<MirrorPrompt | null>(null);
	// True once a draw has come back with nothing to offer. Before a draw starts the card still
	// renders nothing, rather than a premature "no question" flash.
	let noQuestion = $state(false);
	type Step = 'skip' | 'snooze' | 'shuffle' | 'new';
	/** Which control is working, so only that one says so. */
	let working = $state<Step | ''>('');
	const alsoAsked = $derived(prompt === null ? null : promptAlsoAskedNote(prompt));

	async function loadOffered(): Promise<MirrorPrompt | null> {
		return (await getOffered(journalId)) ?? null;
	}

	/**
	 * Drive the engine until this op is off the outbox, or give up after a few seconds.
	 *
	 * Two reasons one `await engine.syncNow()` is not enough: it is single-flight, so a call
	 * made the instant after `enqueue()` can join a cycle that had already claimed its batch
	 * *before* this op existed; and the engine can be mid-backoff from an earlier failure (its
	 * own `nextAttemptAt` guard then makes `syncNow()` a same-tick no-op with no visible sign —
	 * `engine.state()` still reads `'idle'`). A real delay between attempts gives a stale cycle
	 * time to clear and a backoff window time to expire; bounded so a genuinely offline device
	 * does not spin.
	 */
	async function pushAndWait(promptId: string): Promise<void> {
		const deadline = Date.now() + 3000;
		do {
			await engine.syncNow();
			if (!(await isPending(db, promptId))) return;
			await new Promise((resolve) => setTimeout(resolve, 250));
		} while (Date.now() < deadline);
	}

	async function during(step: Step, run: () => Promise<void>): Promise<void> {
		if (working !== '') return;
		working = step;
		try {
			await run();
		} finally {
			working = '';
		}
	}

	/** Mirror-first: the network is only asked when the mirror has nothing offered. */
	async function showOffered(): Promise<boolean> {
		const offered = await loadOffered();
		if (offered === null) return false;
		prompt = offered;
		noQuestion = false;
		return true;
	}

	async function draw(shuffle: boolean): Promise<void> {
		try {
			const drawn = await drawPrompt(journalId, shuffle);
			await putPrompt(db, drawn);
			prompt = await loadOffered();
			noQuestion = prompt === null;
		} catch {
			// Fails soft, never a dialog (UX-PRINCIPLES §13): offline or a server hiccup keeps a
			// question the mirror still offers (a failed shuffle), or falls back to the quiet "tap
			// for one" state. Ask the mirror, not `prompt`: after a skip or snooze, `prompt` still
			// holds the dismissed question so its busy button can stay on screen.
			prompt = await loadOffered();
			noQuestion = prompt === null;
		}
	}

	onMount(() => {
		void (async () => {
			if (!(await showOffered())) await during('new', () => draw(false));
		})();
		// A background sync can land a freshly-offered prompt with no tap from the reader — the
		// same pattern EntryEditor uses to keep its status chip honest after a sync settles.
		return engine.subscribe(() => {
			void loadOffered().then((offered) => {
				if (offered !== null) {
					prompt = offered;
					noQuestion = false;
				}
			});
		});
	});

	function answer(): void {
		if (prompt === null) return;
		void goto(resolve(`/(journaler)/write?prompt=${prompt.id}`));
	}

	async function skip(): Promise<void> {
		if (prompt === null) return;
		const id = prompt.id;
		await during('skip', async () => {
			await skipPrompt(id);
			// Wait for the push, not just the mirror write: an online draw may follow, and the
			// server must see this prompt as no-longer-offered first or it hands the exact same
			// one straight back.
			await pushAndWait(id);
			if (!(await showOffered())) await draw(false);
		});
	}

	async function saveForLater(): Promise<void> {
		if (prompt === null) return;
		const id = prompt.id;
		await during('snooze', async () => {
			const until = new Date(Date.now() + SNOOZE_DAYS * 86_400_000).toISOString();
			await snoozePrompt(id, until);
			// Same race as `skip`: an online re-draw must not beat the snooze to the server.
			await pushAndWait(id);
			if (!(await showOffered())) await draw(false);
		});
	}

	async function shuffle(): Promise<void> {
		await during('shuffle', () => draw(true));
	}
</script>

{#if prompt !== null}
	<p class="text-center text-2xl leading-relaxed font-semibold" data-testid="todays-question-text">
		{prompt.rendered_text}
	</p>
	{#if alsoAsked}
		<p class="mt-2 text-center text-neutral-600" data-testid="todays-question-also-asked">
			{alsoAsked}
		</p>
	{/if}

	<!-- One primary action (UX-PRINCIPLES §7): everything below is visually subordinate.

		 `-mx-4` + `w-[calc(100%+2rem)]` cancel the card's own `p-4`: without them this button is
		 full-width relative to the *card*, not the screen, which is two padded insets deep
		 (`main`'s and this card's). At 100% scale that left ~92% of the screen, just over the
		 ≥90% §4 floor `ux-rules.spec.ts` checks on phones; at a 200% OS font scale — where every
		 rem-based inset doubles but the device's physical pixels do not — the same nesting ate
		 down to ~82%. Bleeding past the card's own padding keeps the button at the screen's true
		 full width at any scale, while the question text above stays comfortably inset. -->
	<button
		type="button"
		class="-mx-4 mt-6 flex min-h-touch-lg w-[calc(100%+2rem)] items-center justify-center rounded-xl bg-neutral-800 text-lg text-white"
		onclick={answer}
		data-testid="todays-question-answer"
		data-primary
	>
		{strings.prompts.answerIt}
	</button>

	<div class="mt-4 flex flex-col gap-2">
		<button
			type="button"
			class="min-h-touch w-full rounded-xl border border-neutral-300 text-neutral-700 disabled:opacity-60"
			onclick={() => void skip()}
			disabled={working !== ''}
			data-busy={working === 'skip' ? '' : undefined}
			data-testid="todays-question-skip"
		>
			{working === 'skip' ? strings.busy.findingQuestion : strings.prompts.skip}
		</button>
		<button
			type="button"
			class="min-h-touch w-full rounded-xl border border-neutral-300 text-neutral-700 disabled:opacity-60"
			onclick={() => void saveForLater()}
			disabled={working !== ''}
			data-busy={working === 'snooze' ? '' : undefined}
			data-testid="todays-question-snooze"
		>
			{working === 'snooze' ? strings.busy.saving : strings.prompts.saveForLater}
		</button>
		<button
			type="button"
			class="min-h-touch w-full rounded-xl border border-neutral-300 text-neutral-700 disabled:opacity-60"
			onclick={() => void shuffle()}
			disabled={working !== ''}
			data-busy={working === 'shuffle' ? '' : undefined}
			data-testid="todays-question-shuffle"
		>
			{working === 'shuffle' ? strings.busy.findingQuestion : strings.prompts.differentQuestion}
		</button>
	</div>
{:else if noQuestion}
	<!-- §13: a quiet status, not an error — tapping tries the same draw again. -->
	<button
		type="button"
		class="flex min-h-touch-lg w-full flex-col items-center justify-center gap-1 text-center text-neutral-600 disabled:opacity-60"
		onclick={() => void during('new', () => draw(false))}
		disabled={working !== ''}
		data-busy={working === 'new' ? '' : undefined}
		data-testid="todays-question-empty"
	>
		{#if working === 'new'}
			<span>{strings.busy.findingQuestion}</span>
		{:else}
			<span>{strings.prompts.noQuestionYet}</span>
			<span class="underline">{strings.prompts.giveMeOne}</span>
		{/if}
	</button>
{:else if working === 'new'}
	<p
		class="text-center text-neutral-700"
		role="status"
		data-testid="todays-question-loading"
		data-busy
	>
		{strings.busy.findingQuestion}
	</p>
{/if}
