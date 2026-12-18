<script lang="ts">
	import { SvelteSet } from 'svelte/reactivity';
	import type { Entry, Visibility } from '#lib/api/entries.ts';
	import {
		listJournalAudiences,
		listJournalReaders,
		type JournalAudience,
		type JournalReader
	} from '#lib/api/journals.ts';
	import { decideVisibility, type VisibilityTargets } from '#lib/journaler/visibilityChoice.ts';
	// Through the outbox, not the wire: a visibility change made offline must survive, and
	// the mirror is what My Journal renders from either way.
	import { setVisibility } from '#lib/sync/entries.ts';
	import { strings } from '#lib/strings.ts';

	let {
		entry,
		journalId,
		onchange,
		initialSharePersonId = null
	}: {
		entry: Entry;
		journalId: string;
		onchange: (entry: Entry) => void;
		/**
		 * Who a freshly narrowed answer was shared with, from `answerAudienceFor` — the one piece
		 * of the current audience the client already knows without a share-list endpoint (see
		 * the `pickedAudiences`/`pickedPeople` comment below, and the possible future
		 * share-list endpoint).
		 */
		initialSharePersonId?: string | null;
	} = $props();

	let dialog = $state<HTMLDialogElement | null>(null);
	let toggleButton = $state<HTMLButtonElement | null>(null);
	let open = $state(false);
	// "The writer is picking individuals", which is not the same as "the entry is already
	// custom". Entering the picking state must not publish anything, so the checkbox list is
	// driven by this flag rather than by `entry.visibility` — otherwise the empty-selection
	// fallback below flips the entry back to private and hides the very list it just opened.
	let customMode = $state(false);
	let audiences = $state<JournalAudience[]>([]);
	let readers = $state<JournalReader[]>([]);
	let loaded = $state(false);
	let error = $state<string | null>(null);
	let notice = $state<string | null>(null);
	let busy = $state(false);

	// The entry API returns no share list, so an entry that is already `custom` cannot generally
	// have its existing targets pre-ticked — `initialSharePersonId` covers only the one case the
	// caller already knows (a just-narrowed private-question answer); anything else still starts
	// empty, and a fresh pick replaces the old one wholesale, exactly what `set_visibility` does
	// anyway. SvelteSet rather than Set: a plain Set mutated in place is not a new value, so the
	// checkboxes would not re-render.
	const pickedAudiences = new SvelteSet<string>();
	const pickedPeople = new SvelteSet<string>();
	// Seeded at most once, on the picker's first ever open in this mount — never again, so a
	// writer who deliberately clears the selection and reopens the dialog does not see the
	// narrowed asker reappear against their own choice.
	let seededInitialShare = false;

	const visibility = $derived(entry.visibility);

	const toggleLabel = $derived(
		visibility === 'standing'
			? strings.publish.keepPrivate
			: visibility === 'private'
				? strings.publish.makeShared
				: strings.publish.chooseWho
	);

	$effect(() => {
		const el = dialog;
		if (!el) return;
		if (open && !el.open) el.showModal();
		else if (!open && el.open) el.close();
	});

	async function apply(next: Visibility, targets: VisibilityTargets): Promise<void> {
		busy = true;
		error = null;
		try {
			const updated = await setVisibility(entry.id, next, targets);
			onchange(updated);
		} catch {
			// §13: a failure is inline status text, never a dialog. The entry keeps whatever
			// visibility the server already had, which is the safe direction.
			error = strings.errors.generic;
		} finally {
			busy = false;
		}
	}

	/** The single visible control (§17): one tap flips between shared and private. */
	function onToggle(): void {
		if (visibility === 'standing') choose('private');
		else if (visibility === 'private') choose('standing');
		else openPicker();
	}

	function openPicker(): void {
		notice = null;
		customMode = visibility === 'custom';
		// Guarded on actually having an id to seed, not merely on "has this opened before":
		// `initialSharePersonId` arrives from an async mirror read (`write/+page.svelte`'s
		// `getPrompt`), so the picker's first-ever open can beat it. Spending the one-shot
		// guard on that empty attempt would strand the writer with the asker never pre-ticked
		// even after the id resolves and a later open could have used it.
		if (!seededInitialShare && customMode && initialSharePersonId !== null) {
			seededInitialShare = true;
			pickedPeople.add(initialSharePersonId);
		}
		open = true;
		if (loaded) return;
		Promise.all([listJournalAudiences(journalId), listJournalReaders(journalId)])
			.then(([groups, people]) => {
				audiences = groups;
				readers = people;
				loaded = true;
			})
			.catch(() => (error = strings.errors.generic));
	}

	/** Every radio tap and every checkbox toggle funnels through the pure decision. */
	function choose(next: Visibility): void {
		const decision = decideVisibility(visibility, next, {
			audience_ids: [...pickedAudiences],
			person_ids: [...pickedPeople]
		});
		customMode = decision.customMode;
		notice = decision.notice;
		if (decision.clearSelection) {
			pickedAudiences.clear();
			pickedPeople.clear();
		}
		if (decision.save) void apply(decision.save.visibility, decision.save.targets);
	}

	function toggleAudience(id: string): void {
		if (!pickedAudiences.delete(id)) pickedAudiences.add(id);
		choose('custom');
	}

	function togglePerson(id: string): void {
		if (!pickedPeople.delete(id)) pickedPeople.add(id);
		choose('custom');
	}
</script>

<div class="mt-4">
	<button
		bind:this={toggleButton}
		type="button"
		class="min-h-touch w-full rounded-xl border border-neutral-400 px-4"
		onclick={onToggle}
		disabled={busy}
		data-testid="visibility-toggle"
	>
		{toggleLabel}
	</button>

	<!-- One level deeper (§22): the full picker is denser, but it is never the first thing
		 the writer meets. Hidden once `visibility === 'custom'` — the toggle above already
		 reads `chooseWho` and opens the same picker then, so this link would just duplicate it. -->
	{#if visibility !== 'custom'}
		<button
			type="button"
			class="mt-2 inline-flex min-h-touch items-center underline"
			onclick={openPicker}
			data-testid="visibility-choose"
		>
			{strings.publish.chooseWho}
		</button>
	{/if}

	{#if error}
		<p class="mt-2 text-neutral-700" role="status" data-testid="visibility-error">{error}</p>
	{/if}
	{#if notice}
		<p class="mt-2 text-neutral-700" role="status" data-testid="visibility-notice">{notice}</p>
	{/if}
</div>

<dialog
	bind:this={dialog}
	onclose={() => {
		open = false;
		// The dialog can be opened from either the toggle or the "one level deeper" link
		// (line ~163), and that link is hidden the moment `choose()` moves visibility to
		// `custom` while the dialog is still open — so the browser's own restore-focus-to-
		// invoker step can find nothing there to restore to and silently drops focus to
		// <body> (confirmed: Escape-closing after picking custom via the link leaves
		// `document.activeElement` as `<body>`). The toggle is the one control that always
		// exists, so send focus there explicitly rather than trust native restoration.
		toggleButton?.focus();
	}}
	aria-labelledby="visibility-dialog-title"
	class="m-0 mt-auto w-full max-w-2xl rounded-t-2xl p-0 backdrop:bg-black/40 sm:mx-auto sm:mb-auto sm:rounded-2xl"
	data-testid="visibility-dialog"
>
	<div class="p-6">
		<h2 id="visibility-dialog-title" class="text-2xl font-semibold">
			{strings.publish.chooseWhoHeading}
		</h2>

		<div class="mt-4 flex flex-col gap-1">
			<label class="flex min-h-touch items-center gap-3">
				<input
					type="radio"
					name="visibility"
					checked={visibility === 'standing' && !customMode}
					onchange={() => choose('standing')}
					disabled={busy}
					data-testid="visibility-option-standing"
				/>
				<span>{strings.publish.chooseWhoStanding}</span>
			</label>
			<label class="flex min-h-touch items-center gap-3">
				<input
					type="radio"
					name="visibility"
					checked={visibility === 'private' && !customMode}
					onchange={() => choose('private')}
					disabled={busy}
					data-testid="visibility-option-private"
				/>
				<span>{strings.publish.chooseWhoPrivate}</span>
			</label>
			<label class="flex min-h-touch items-center gap-3">
				<input
					type="radio"
					name="visibility"
					checked={customMode || visibility === 'custom'}
					onchange={() => choose('custom')}
					disabled={busy}
					data-testid="visibility-option-custom"
				/>
				<span>{strings.publish.chooseWhoCustom}</span>
			</label>
		</div>

		{#if customMode}
			<div class="mt-4 border-t border-neutral-300 pt-4">
				{#if loaded && audiences.length === 0 && readers.length === 0}
					<p class="text-neutral-700">{strings.publish.noAudiences}</p>
				{:else}
					{#each audiences as audience (audience.id)}
						<label class="flex min-h-touch items-center gap-3">
							<input
								type="checkbox"
								checked={pickedAudiences.has(audience.id)}
								onchange={() => toggleAudience(audience.id)}
								disabled={busy}
								data-testid="visibility-audience"
							/>
							<span>{audience.name}</span>
						</label>
					{/each}
					{#each readers as reader (reader.id)}
						<label class="flex min-h-touch items-center gap-3">
							<input
								type="checkbox"
								checked={pickedPeople.has(reader.id)}
								onchange={() => togglePerson(reader.id)}
								disabled={busy}
								data-testid="visibility-person"
							/>
							<span>{reader.display_name}</span>
						</label>
					{/each}
				{/if}
			</div>
		{/if}

		{#if error}
			<p class="mt-3 text-neutral-700" role="status">{error}</p>
		{/if}
		{#if notice}
			<p class="mt-3 text-neutral-700" role="status">{notice}</p>
		{/if}

		<!-- Every choice above already applied (§5). Done only closes. -->
		<button
			type="button"
			class="mt-6 min-h-touch-lg w-full rounded-xl border border-neutral-400"
			onclick={() => (open = false)}
			data-testid="visibility-done"
		>
			{strings.publish.chooseWhoDone}
		</button>
	</div>
</dialog>
