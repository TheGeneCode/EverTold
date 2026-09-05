<script lang="ts">
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import EntryEditor from '$lib/components/EntryEditor.svelte';
	import ResumeDraftNotice from '$lib/components/ResumeDraftNotice.svelte';
	import { ownJournalId } from '$lib/journaler/ownJournal';
	import { readResumeNoticeSuppressed, suppressResumeNotice } from '$lib/journaler/prefs';
	import { pickResumableDraft } from '$lib/journaler/resumeDraft';
	import type { MirrorEntry, MirrorPrompt } from '$lib/sync/db';
	import { db } from '$lib/sync/db';
	import { listEntries } from '$lib/sync/entries';
	import { getPrompt } from '$lib/sync/prompts';
	import { readAuth } from '$lib/sync/session';
	import { strings } from '$lib/strings';

	let journalId = $state<string | null>(null);
	let failed = $state(false);
	let answeredPrompt = $state<MirrorPrompt | null>(null);
	let journalerPersonId = $state<string | null>(null);

	// `|| null` (not `??`), deliberately: a bare `?prompt=` with no value parses as `''`, which
	// is not "absent" but must behave like it — an empty id would otherwise reach `createEntry`
	// and `markAnswered` as a real-looking value instead of "no prompt linked".
	const answeredPromptId = $derived(page.url.searchParams.get('prompt') || null);
	/** The escape hatch from the banner: Write still has to be able to mean a blank page. */
	const forceNew = $derived(page.url.searchParams.get('new') === '1');
	/** Where "Start a new story instead" goes — see the lint note at its `<a>` below. */
	const newHref = `${resolve('/write')}?new=1`;

	/** The unfinished story this visit picked up, or null for a blank page. */
	let resumed = $state<MirrorEntry | null>(null);
	/**
	 * The editor seeds its text once, at mount (`EntryEditor.svelte`'s `untrack`), so it must
	 * not render until this is true — a mount before the mirror answers would seed a blank page
	 * and the resumed story would never appear.
	 */
	let resumeResolved = $state(false);
	let showNotice = $state(false);

	$effect(() => {
		// Cache first, so Write opens with no connection — the one screen an elder is most
		// likely to reach for in airplane mode.
		ownJournalId()
			.then((id) => {
				if (id === null) failed = true;
				else journalId = id;
			})
			.catch(() => (failed = true));
		readAuth(db)
			.then((auth) => (journalerPersonId = auth?.person_id ?? null))
			.catch(() => (journalerPersonId = null));
	});

	$effect(() => {
		const id = journalId;
		const blank = forceNew;
		const promptId = answeredPromptId;
		if (id === null) return;

		// A slow `listEntries()` from a previous run must never win a race against a newer one —
		// e.g. the writer taps "Start a new story instead" while the resume read is still in
		// flight, `forceNew` flips this effect straight to the blank branch, and the stale read
		// then resolves after: without this guard its `.then()` would overwrite the blank page
		// that was already committed, resurrecting the old draft under a URL that promised
		// blank. The cleanup below runs before every re-run (and on unmount), which is exactly
		// when a run stops being the current one.
		let current = true;

		resumeResolved = false;
		if (blank) {
			resumed = null;
			showNotice = false;
			resumeResolved = true;
			return () => (current = false);
		}
		// Mirror-only, like every other read on this screen: offline is the state this whole
		// feature exists for, and a network miss must never cost somebody their blank page.
		listEntries(id)
			.then((entries) => {
				if (!current) return;
				resumed = pickResumableDraft(entries, promptId);
				showNotice = resumed !== null && !readResumeNoticeSuppressed();
			})
			.catch(() => {
				if (!current) return;
				// A mirror that will not open is not something the writer can act on. Fall through
				// to the ordinary blank page rather than putting an error above their story.
				resumed = null;
				showNotice = false;
			})
			.finally(() => {
				if (current) resumeResolved = true;
			});

		return () => (current = false);
	});

	/**
	 * The question shown above the title, if there is one. On a resume it comes from the story
	 * itself, so picking up a half-written answer still shows what was asked.
	 *
	 * Note this is *only* the display link. `answeredPromptId` — the prop that actually links a
	 * new story to a question at create time — is left untouched, because a resumed story was
	 * already linked (or deliberately not) when it was minted.
	 */
	const contextPromptId = $derived(answeredPromptId ?? resumed?.answered_prompt_id ?? null);

	$effect(() => {
		const id = contextPromptId;
		if (id === null) {
			answeredPrompt = null;
			return;
		}
		// Mirror-only, same as every other prompt read (sync/prompts.ts): a miss here just
		// means today's plain Write, never a dialog.
		getPrompt(id)
			.then((prompt) => (answeredPrompt = prompt ?? null))
			.catch(() => (answeredPrompt = null));
	});

	function dismissNotice(): void {
		showNotice = false;
	}

	function neverShowNotice(): void {
		suppressResumeNotice();
		showNotice = false;
	}
</script>

<svelte:head><title>{strings.titles.write}</title></svelte:head>

{#if journalId && resumeResolved}
	<h1 class="mt-4 text-2xl font-semibold">{strings.journaler.tabWrite}</h1>
	{#if showNotice && resumed}
		<ResumeDraftNotice
			writtenOn={new Date(resumed.updated_at).toLocaleDateString()}
			onclose={dismissNotice}
			onnevershow={neverShowNotice}
		/>
	{/if}
	{#if resumed}
		<!-- Deliberately outside `ResumeDraftNotice`, and tied to `resumed` rather than to
			 `showNotice`: once "Don't show me this again" is ticked the banner never renders again,
			 and an escape hatch that lives inside it would vanish with it, leaving no way back to a
			 blank page. Positioned below the banner when shown, understated — §5 keeps writing the
			 one primary action on this screen, and this is a way out, not a second invitation. -->
		<!-- eslint-disable svelte/no-navigation-without-resolve -- the destination *is*
			 `resolve('/write')`; the rule only recognises the call as the whole attribute value, and
			 a query string is the one thing `resolve` cannot carry (same precedent as `find()` in
			 `/journal`). Reported on the attribute, so it needs the block form, not next-line. -->
		<a
			class="mt-1 inline-flex min-h-touch items-center text-neutral-700 underline"
			href={newHref}
			data-testid="resume-draft-new"
		>
			{strings.resumeDraft.startNew}
		</a>
		<!-- eslint-enable svelte/no-navigation-without-resolve -->
	{/if}
	<!-- The editor seeds its text once at mount, so it has to be rebuilt when the story it is
		 seeded from changes — navigating from /write to /write?new=1 without this would keep
		 the resumed words on screen under a blank page's URL. -->
	{#key resumed?.id ?? 'new'}
		<EntryEditor
			entry={resumed}
			{journalId}
			{answeredPromptId}
			{answeredPrompt}
			{journalerPersonId}
		/>
	{/key}
{:else if failed}
	<p class="mt-4" data-testid="write-error">{strings.errors.offline}</p>
{:else}
	<p class="mt-4" data-testid="write-loading">{strings.errors.loading}</p>
{/if}
