<script lang="ts">
	import { resolve } from '$app/paths';
	import type { Entry } from '#lib/api/entries.ts';
	import VisibilityOverride from '#lib/components/VisibilityOverride.svelte';
	import { confirmationFor } from '#lib/journaler/entryDisplay.ts';
	// Through the outbox, not the wire: publishing is a Journaler write like any other, and
	// offline it must queue rather than fail (UX-PRINCIPLES §13).
	import { publishEntry } from '#lib/sync/entries.ts';
	import { strings } from '#lib/strings.ts';

	let {
		entry,
		journalId,
		onsaved,
		flush,
		notice = null,
		initialSharePersonId = null
	}: {
		entry: Entry | null;
		journalId: string;
		onsaved: (entry: Entry) => void;
		/** The editor's autosave flush. The last keystroke must land before we publish. */
		flush: () => Promise<void>;
		/** What the composer should say about who will read this answer, or null for nothing unusual. */
		notice?: string | null;
		/** Who a freshly narrowed answer is shared with — pre-ticks the picker's first open. */
		initialSharePersonId?: string | null;
	} = $props();

	let saved = $state<Entry | null>(null);
	let saving = $state(false);
	let error = $state<string | null>(null);

	// Named audiences are not carried on the entry, so a custom save falls back to the
	// generic "only the people I pick" phrasing rather than inventing a name.
	const confirmation = $derived(saved === null ? null : confirmationFor(saved, null));

	async function save(): Promise<void> {
		saving = true;
		error = null;
		try {
			// Order matters: flush first, so the text on screen is the text that gets published.
			await flush();
			const target = saved ?? entry;
			if (target === null) {
				// Nothing was ever typed, so no draft row exists to publish. Saying so beats a
				// silent no-op.
				error = strings.errors.generic;
				return;
			}
			const published = await publishEntry(target.id);
			saved = published;
			onsaved(published);
		} catch {
			// The text is untouched and already mirrored locally — this is a retry prompt,
			// never a dialog and never a state that loses writing (§13).
			error = strings.errors.generic;
		} finally {
			saving = false;
		}
	}

	// The entry the visibility control operates on: whatever was last confirmed published, or
	// else the still-drafting entry, so the toggle is live from the first autosave — not only
	// after Save is tapped (BACKLOG.md #2).
	const overridable = $derived(saved ?? entry);

	function onVisibilityChange(updated: Entry): void {
		// `confirmation` is derived straight from `saved`'s visibility (entryDisplay.ts
		// confirmationFor), so only update it once a save has actually confirmed — a pre-save
		// visibility change must not flip on the "Saved…" banner before Save was ever tapped.
		if (saved !== null) saved = updated;
		onsaved(updated);
	}
</script>

<div class="mt-6">
	{#if confirmation}
		<!-- §13: loud, warm, and it stays put. It must not auto-hide — the whole point is that
			 the writer sees it. -->
		<div
			class="rounded-2xl bg-emerald-50 p-6 text-center text-2xl leading-relaxed font-semibold text-emerald-900"
			role="status"
			aria-live="polite"
			data-testid="save-confirmation"
		>
			{confirmation}
		</div>

		<a
			class="mt-4 flex min-h-touch items-center justify-center underline"
			href={resolve('/(journaler)/journal')}
			data-testid="save-back"
		>
			{strings.journal.backToJournal}
		</a>
	{:else}
		<!-- The one primary action on the screen (§7). No trash control lives here (§12). -->
		<button
			type="button"
			class="min-h-touch-lg w-full rounded-2xl bg-neutral-900 px-6 text-xl font-semibold text-white disabled:opacity-60"
			onclick={save}
			disabled={saving}
			data-testid="entry-save"
			data-primary
		>
			{saving ? strings.publish.saving : strings.publish.save}
		</button>
	{/if}

	{#if notice}
		<!-- Above the widen control, not below it: the sentence explains what the control is
			 there to change. Plain text, no dialog (UX-PRINCIPLES 13). -->
		<p class="mt-6 text-lg leading-relaxed text-neutral-800" data-testid="answer-audience-notice">
			{notice}
		</p>
	{/if}

	{#if overridable}
		<!-- Live from the first autosave, not just after publish (BACKLOG.md #2): the writer
			 can flip to private before ever tapping Save. -->
		<VisibilityOverride
			entry={overridable}
			{journalId}
			onchange={onVisibilityChange}
			{initialSharePersonId}
		/>
	{/if}

	{#if error}
		<p class="mt-3 text-center text-neutral-700" role="status" data-testid="save-error">
			{error}
		</p>
		<button
			type="button"
			class="mt-2 min-h-touch w-full rounded-xl border border-neutral-400"
			onclick={save}
			disabled={saving}
			data-testid="save-retry"
		>
			{strings.publish.retry}
		</button>
	{/if}
</div>
