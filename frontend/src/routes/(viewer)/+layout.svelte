<script lang="ts">
	import { onMount } from 'svelte';
	import { afterNavigate, goto } from '$app/navigation';
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import { fetchHelpContact, type HelpContact } from '$lib/api/auth';
	import { authState } from '$lib/boot/authState.svelte';
	import NotificationBell from '$lib/components/NotificationBell.svelte';
	import SettingsSheet from '$lib/components/SettingsSheet.svelte';
	import { applyTextSize, readTextSize } from '$lib/journaler/prefs';
	import { guardShell } from '$lib/shell/guard';
	import { reserveBottomBarSpace } from '$lib/shell/bottomBar';
	import { stickyHeader } from '$lib/shell/stickyHeader';
	import { strings } from '$lib/strings';
	import { db, type MirrorJournal } from '$lib/sync/db';
	import { cachedJournals, refreshJournals } from '$lib/sync/journals';
	import { readAuth } from '$lib/sync/session';
	import { journalSwitchDestination } from '$lib/viewer/journalSwitch';
	import { readableJournals } from '$lib/viewer/selection';
	import { selectedJournal } from '$lib/viewer/selectedJournal.svelte';

	/**
	 * The Viewer's shell — the sibling of `(journaler)/+layout.svelte`, and bound by the same
	 * rules (UX-PRINCIPLES §22): worded tabs, ≥48px targets, one fixed bottom region, no
	 * hamburger, no hover-only affordance.
	 */

	let { children } = $props();

	/**
	 * Gates the whole shell — a stale bookmark, browser back/forward, or a pasted URL must
	 * never show a Journaler-with-no-grants the Viewer's feed and tab bar (BACKLOG.md #1, the
	 * same gap `admin/+layout.svelte` closed first). Allowed whenever the signed-in person
	 * holds a grant on somebody else's journal, even if they also write one of their own — the
	 * "back to my journal" link below assumes exactly that combination is legitimate.
	 *
	 * `is_steward` is deliberately not consulted. It never protected anything here: being a
	 * Steward is not evidence you do not also read. The check that keeps a non-Steward out of
	 * the administration surface is `routes/admin/+layout.svelte`'s own guard, and that one is
	 * untouched.
	 */
	let allowed = $state(false);

	$effect(() => {
		void guardShell((facts) => facts.has_grants).then((ok) => (allowed = ok));
	});

	let help = $state<HelpContact | null>(null);
	let journals = $state<MirrorJournal[]>([]);
	let settingsOpen = $state(false);
	/**
	 * Whether this reader also writes a journal of their own — the "back to my journal" link. A
	 * Journaler who follows the Family tab into this shell would otherwise be stranded: the Viewer
	 * tab bar has no route back to their own writing, and §7 says a screen must never be a dead
	 * end.
	 *
	 * Derived rather than copied at mount so a Viewer given a journal while their app is open
	 * (`plans/complete/15 - multi-role-people/`) sees the link on the next foreground, with no
	 * relaunch.
	 */
	const ownJournal = $derived(authState.current?.journal_id != null);

	/**
	 * Whose journal the reader is pointed at lives in `selectedJournal`, not in a field here.
	 * The header switcher is the shell's only control for it, and `/ask` renders the same answer
	 * — two copies of it is exactly the divergence BACKLOG.md #21 was.
	 */
	const selectedId = $derived(selectedJournal.id);
	const selected = $derived(journals.find((journal) => journal.id === selectedId) ?? null);

	/** Adopt a list of journals, keeping the remembered choice when it is still reachable. */
	function adopt(all: MirrorJournal[], personId: string): void {
		journals = readableJournals(all, personId);
		selectedJournal.settle(journals);
	}

	onMount(() => {
		// Apply the stored text size before first paint, so a reader who chose Larger never sees
		// a flash of small type. Same reasoning as the Journaler shell.
		applyTextSize(readTextSize(), document.documentElement);

		fetchHelpContact()
			.then((contact) => (help = contact))
			.catch(() => {
				// A missing help footer must never block reading (§14): stay null and render
				// nothing rather than surfacing an error nobody can act on.
			});

		void (async () => {
			// Seed from Dexie only when the boot path has not published yet: an offline hard refresh
			// straight into a viewer URL has no `identity()` answer to read.
			if (authState.current === null) {
				const cached = await readAuth(db);
				// Re-checked *after* the await, not only before it. A Dexie read always crosses a
				// microtask, and the boot path can publish a fresher answer inside that gap — seeding
				// unconditionally would overwrite it with the older cached row, and the "back to my
				// journal" link would vanish again with no action of the reader's.
				if (authState.current === null) authState.set(cached);
			}
			const auth = authState.current;
			if (auth === null) return;
			// Cache first so an offline boot still names the journal in the tab, then correct it
			// from the server when there is a connection.
			adopt(await cachedJournals(), auth.person_id);
			const { journals: fresh } = await refreshJournals();
			adopt(fresh, auth.person_id);
		})();
	});

	// The sheet's own trash-adjacent links (About, export) navigate, and `showModal()` makes
	// everything behind a dialog inert — left open, it would render the next screen and then
	// refuse every tap on it. Same reasoning as `(journaler)/+layout.svelte`.
	afterNavigate(() => {
		settingsOpen = false;
	});

	function choose(journalId: string): void {
		selectedJournal.choose(journalId);
		// Picking a name has to refresh the screen under the dropdown, and only some screens
		// refresh themselves: the tab-bar link, the switcher's value and `/ask`'s composer all
		// update reactively off the shared selection, but a page keyed off `page.params.id` sees
		// nothing of this state change and keeps rendering the journal the reader just left.
		// Which routes those are is `journalSwitch.ts`'s table rather than a condition here —
		// a prefix test in this spot is what left `/read/[id]` out for a whole release
		// (BACKLOG.md #20).
		const destination = journalSwitchDestination(page.url.pathname);
		if (destination !== null) void goto(resolve(destination, { id: journalId }));
	}

	function isActive(path: string): boolean {
		return page.url.pathname === path;
	}
</script>

{#if allowed}
	<!-- `flex-wrap`: at a large OS font scale the bell and Settings together are wider than a
	 phone, and a nowrap header pushes them off the right-hand edge — which widens the layout
	 viewport, which drags the fixed tab bar out with it (§6). Wrapping costs a row and keeps
	 every control on screen.

	 `use:stickyHeader`: these controls are the header's whole reason to exist, and a doorway that
	 scrolls off the top of a long journal is one an elder pays for repeatedly (BACKLOG.md #7).
	 The action pins the header only while it and the bottom bar leave half the viewport for
	 content — at 200% font scale on a 390px phone they do not, and it stays in flow. -->
	<header
		class="no-print mx-auto flex w-full max-w-2xl flex-wrap items-center justify-between gap-3 px-4 py-2"
		use:stickyHeader
	>
		<!-- One journal is the ordinary case, and an empty or single-option control is clutter a
		 reader has to think about (§19), so the switcher exists only when there is a choice. -->
		{#if journals.length > 1}
			<div class="flex items-center gap-2">
				<label class="text-base text-neutral-700" for="viewer-journal-switcher">
					{strings.viewer.switcherLabel}
				</label>
				<select
					id="viewer-journal-switcher"
					class="min-h-touch rounded-xl border border-neutral-400 px-3"
					value={selectedId}
					onchange={(event) => choose(event.currentTarget.value)}
					data-testid="journal-switcher"
				>
					{#each journals as journal (journal.id)}
						<option value={journal.id}>{journal.journaler_display_name}</option>
					{/each}
				</select>
			</div>
		{:else}
			<div></div>
		{/if}

		<!-- Wraps for the same reason the header does: back-link + bell + Settings in one nowrap row
		 is wider than a phone once the OS font scale is up, and this inner row overflowing is
		 enough on its own to widen the page. -->
		<div class="flex flex-wrap items-center justify-end gap-3" data-testid="viewer-bell-slot">
			{#if ownJournal}
				<!-- Only for a Journaler who also reads: for a pure Viewer there is no own journal to
				 go back to, and a link to one would be a promise the app cannot keep. -->
				<a
					class="flex min-h-touch items-center gap-2 rounded-xl border border-neutral-400 px-4"
					href={resolve('/home')}
					data-testid="viewer-back-to-own"
				>
					<svg
						width="20"
						height="20"
						viewBox="0 0 24 24"
						fill="none"
						stroke="currentColor"
						stroke-width="2"
						stroke-linecap="round"
						stroke-linejoin="round"
						aria-hidden="true"
					>
						<path d="M12 19 5 12l7-7" />
						<path d="M5 12h14" />
					</svg>
					{strings.viewer.backToOwn}
				</a>
			{/if}
			<NotificationBell />
			<button
				type="button"
				class="min-h-touch rounded-xl border border-neutral-400 px-4"
				onclick={() => (settingsOpen = true)}
				data-testid="settings-open"
			>
				{strings.journaler.settings}
			</button>
		</div>
	</header>

	<main class="mx-auto w-full max-w-2xl px-4 pb-[calc(var(--bottom-bar,10rem)+1rem)]">
		{@render children()}
	</main>

	<!-- The help footer and the tab bar share one fixed region pinned to the bottom of the
	 viewport; `--bottom-bar` (published by `reserveBottomBarSpace`, which measures this element)
	 is what <main> reserves so content never hides behind it — a constant could not, now that
	 the bar wraps onto a second row at large font scales. The bottom inset keeps both clear of
	 the iPhone home indicator (app.html sets viewport-fit=cover). -->
	<div
		class="no-print fixed inset-x-0 bottom-0 border-t border-neutral-300 bg-white pb-[env(safe-area-inset-bottom)]"
		use:reserveBottomBarSpace
	>
		{#if help}
			<div
				class="mx-auto flex max-w-2xl justify-center px-4 py-1 text-center"
				data-testid="help-footer"
			>
				{#if help.phone}
					<a class="flex min-h-touch items-center underline" href={`tel:${help.phone}`}>
						{strings.journaler.needHelpCall(help.steward_name)}
					</a>
				{:else}
					<span class="flex min-h-touch items-center">
						{strings.journaler.needHelpNoPhone(help.steward_name)}
					</span>
				{/if}
			</div>
		{/if}

		<!-- A grid, not a wrapping flex row — same reasoning as the Journaler shell's tab bar: at a
		 large OS font scale the tabs no longer fit across a phone, and `auto-fit`/`minmax` packs
		 as many per row as actually fit rather than a plain `flex-wrap`'s one-per-row collapse,
		 which grew the bar to well over half the screen. -->
		<nav
			aria-label={strings.nav.mainLabel}
			class="mx-auto grid max-w-2xl grid-cols-[repeat(auto-fit,minmax(5.5rem,1fr))]"
		>
			<a
				href={resolve('/feed')}
				class="flex min-h-touch-lg min-w-0 flex-col items-center justify-center gap-1 px-1 text-center text-neutral-600 aria-[current=page]:font-semibold aria-[current=page]:text-neutral-900"
				aria-current={isActive('/feed') ? 'page' : undefined}
				data-testid="tab-feed"
			>
				<svg
					width="24"
					height="24"
					viewBox="0 0 24 24"
					fill="none"
					stroke="currentColor"
					stroke-width="2"
					stroke-linecap="round"
					stroke-linejoin="round"
					aria-hidden="true"
				>
					<path d="M3 10.5 12 3l9 7.5" />
					<path d="M5 9.5V21h14V9.5" />
				</svg>
				<span class="break-words">{strings.viewer.tabHome}</span>
			</a>

			{#if selected}
				<a
					href={resolve('/(viewer)/journals/[id]', { id: selected.id })}
					class="flex min-h-touch-lg min-w-0 flex-col items-center justify-center gap-1 px-1 text-center text-neutral-600 aria-[current=page]:font-semibold aria-[current=page]:text-neutral-900"
					aria-current={page.url.pathname.startsWith('/journals/') ? 'page' : undefined}
					data-testid="tab-journal"
				>
					<svg
						width="24"
						height="24"
						viewBox="0 0 24 24"
						fill="none"
						stroke="currentColor"
						stroke-width="2"
						stroke-linecap="round"
						stroke-linejoin="round"
						aria-hidden="true"
					>
						<path d="M4 4.5A2.5 2.5 0 0 1 6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5Z" />
						<path d="M4 17.5A2.5 2.5 0 0 1 6.5 15H20" />
					</svg>
					<span class="break-words"
						>{strings.viewer.tabJournal(selected.journaler_display_name)}</span
					>
				</a>
			{/if}

			<a
				href={resolve('/search')}
				class="flex min-h-touch-lg min-w-0 flex-col items-center justify-center gap-1 px-1 text-center text-neutral-600 aria-[current=page]:font-semibold aria-[current=page]:text-neutral-900"
				aria-current={isActive('/search') ? 'page' : undefined}
				data-testid="tab-search"
			>
				<svg
					width="24"
					height="24"
					viewBox="0 0 24 24"
					fill="none"
					stroke="currentColor"
					stroke-width="2"
					stroke-linecap="round"
					stroke-linejoin="round"
					aria-hidden="true"
				>
					<circle cx="11" cy="11" r="7" />
					<path d="m16.5 16.5 4 4" />
				</svg>
				<span class="break-words">{strings.search.journalerAction}</span>
			</a>

			<a
				href={resolve('/ask')}
				class="flex min-h-touch-lg min-w-0 flex-col items-center justify-center gap-1 px-1 text-center text-neutral-600 aria-[current=page]:font-semibold aria-[current=page]:text-neutral-900"
				aria-current={isActive('/ask') ? 'page' : undefined}
				data-testid="tab-ask"
			>
				<svg
					width="24"
					height="24"
					viewBox="0 0 24 24"
					fill="none"
					stroke="currentColor"
					stroke-width="2"
					stroke-linecap="round"
					stroke-linejoin="round"
					aria-hidden="true"
				>
					<path d="M9.2 9a3 3 0 1 1 4.2 2.7c-.9.4-1.4 1.2-1.4 2.1v.4" />
					<path d="M12 17.5h.01" />
					<circle cx="12" cy="12" r="9.5" />
				</svg>
				<span class="break-words">{strings.viewer.tabAsk}</span>
			</a>
		</nav>
	</div>

	<SettingsSheet open={settingsOpen} onclose={() => (settingsOpen = false)} />
{/if}
