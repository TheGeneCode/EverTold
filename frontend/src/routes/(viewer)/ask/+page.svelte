<script lang="ts">
	import { page } from '$app/state';
	import { entryHeading } from '$lib/journaler/entryDisplay';
	import { strings } from '$lib/strings';
	import { db, type MirrorJournal } from '$lib/sync/db';
	import { getEntry } from '$lib/sync/entries';
	import { cachedJournals } from '$lib/sync/journals';
	import { askQuestion } from '$lib/sync/prompts';
	import { readAuth } from '$lib/sync/session';
	import {
		pickSelectedJournal,
		readSelectedJournalId,
		readableJournals
	} from '$lib/viewer/selection';

	/**
	 * Asking a question, free-standing or about one story.
	 *
	 * The write goes through `askQuestion`, which mirrors optimistically and queues an outbox
	 * op — so the send works with no connection and the words are never lost waiting for one.
	 * Phase 6 adds the list of questions already asked, and moves this composer inline onto the
	 * reading view; the screen stays, because the tab does.
	 */

	let personId = $state<string | null>(null);
	let journal = $state<MirrorJournal | null>(null);
	let aboutTitle = $state<string | null>(null);
	let text = $state('');
	let sending = $state(false);
	let sent = $state(false);
	let error = $state<string | null>(null);
	/** The screen could not work out who to ask — distinct from having nobody to ask. */
	let loadFailed = $state(false);

	const aboutEntryId = $derived(page.url.searchParams.get('about'));
	const canSend = $derived(
		personId !== null && journal !== null && text.trim().length > 0 && !sending
	);

	$effect(() => {
		const about = aboutEntryId;
		void (async () => {
			try {
				const auth = await readAuth(db);
				// Not knowing who is asking is a failure, not an empty state: "there is nobody to
				// ask" would be a plain untruth to somebody whose family is right there.
				if (auth === null) {
					loadFailed = true;
					return;
				}
				personId = auth.person_id;

				const journals = readableJournals(await cachedJournals(), auth.person_id);
				// A question about a story belongs to that story's journal, whatever the tab is
				// currently pointed at — otherwise it would reach the wrong person entirely.
				const entry = about === null ? undefined : await getEntry(about);
				aboutTitle = entry === undefined ? null : entryHeading(entry);
				journal =
					journals.find((candidate) => candidate.id === entry?.journal_id) ??
					pickSelectedJournal(journals, readSelectedJournalId());
			} catch {
				loadFailed = true;
			}
		})();
	});

	async function send(): Promise<void> {
		if (personId === null || journal === null || text.trim().length === 0) return;
		sending = true;
		error = null;
		try {
			await askQuestion(journal.id, personId, text.trim(), aboutEntryId);
			text = '';
			sent = true;
		} catch {
			// §13: the words are still in the box, and the copy says so.
			error = strings.prompts.composeFailed;
		} finally {
			sending = false;
		}
	}
</script>

<svelte:head><title>{strings.titles.ask}</title></svelte:head>

<h1 class="mt-4 text-2xl font-semibold">{strings.viewer.askTitle}</h1>

{#if aboutTitle}
	<p class="mt-1 text-neutral-600" data-testid="ask-about">{strings.viewer.askAbout(aboutTitle)}</p>
{/if}

{#if loadFailed}
	<p class="mt-4" data-testid="ask-error">{strings.errors.generic}</p>
{:else if journal === null}
	<p class="mt-4" data-testid="ask-nobody">{strings.viewer.askNobody}</p>
{:else}
	<label class="mt-6 block text-lg" for="ask-text">
		{strings.viewer.askLabel(journal.journaler_display_name)}
	</label>
	<textarea
		id="ask-text"
		class="mt-2 min-h-40 w-full rounded-2xl border border-neutral-400 p-4 text-lg"
		placeholder={strings.viewer.askPlaceholder}
		bind:value={text}
		oninput={() => (sent = false)}
		data-testid="ask-text"></textarea>

	<button
		type="button"
		class="mt-6 flex min-h-touch-lg w-full items-center justify-center rounded-2xl bg-neutral-900 px-6 text-xl font-semibold text-white disabled:opacity-50"
		disabled={!canSend}
		onclick={send}
		data-testid="ask-submit"
	>
		{sending ? strings.viewer.askSending : strings.viewer.askSubmit}
	</button>

	<p class="mt-3" role="status" aria-live="polite" data-testid="ask-status">
		{#if error}
			{error}
		{:else if sent}
			{strings.viewer.askSent}
		{/if}
	</p>
{/if}
