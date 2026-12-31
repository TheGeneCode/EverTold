<script lang="ts">
	import { SvelteSet } from 'svelte/reactivity';
	import type { Entry, Visibility } from '#lib/api/entries.ts';
	import {
		listJournalAudiences,
		listJournalReaders,
		type JournalAudience,
		type JournalReader
	} from '#lib/api/journals.ts';
	import {
		decideVisibility,
		initialSelection,
		type VisibilityTargets
	} from '#lib/journaler/visibilityChoice.ts';
	// Through the outbox, not the wire: a visibility change made offline must survive, and
	// the mirror is what My Journal renders from either way.
	import { setVisibility } from '#lib/sync/entries.ts';
	import { strings } from '#lib/strings.ts';

	let {
		entry,
		journalId,
		onchange
	}: {
		entry: Entry;
		journalId: string;
		onchange: (entry: Entry) => void;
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

	// Pre-ticked from the entry's current share list (`initialSelection`).
	// `set_visibility` replaces the list wholesale, so an unticked existing target would silently
	// lose access. SvelteSet rather than Set: a plain Set mutated in place is not a new value, so
	// the checkboxes would not re-render.
	const pickedAudiences = new SvelteSet<string>();
	const pickedPeople = new SvelteSet<string>();
	// Seeded from the entry's share list at most once per mount. After that, the local sets are
	// what the writer last saved, and reseeding from a not-yet-updated `entry` prop could drop a
	// toggle still in flight.
	let seeded = false;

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
		if (!seeded) {
			seeded = true;
			const start = initialSelection(entry);
			start.audience_ids.forEach((id) => pickedAudiences.add(id));
			start.person_ids.forEach((id) => pickedPeople.add(id));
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
		data-busy={busy ? '' : undefined}
		data-testid="visibility-toggle"
	>
		{busy ? strings.busy.saving : toggleLabel}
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
