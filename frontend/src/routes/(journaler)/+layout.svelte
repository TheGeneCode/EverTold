<script lang="ts">
	import { onMount } from 'svelte';
	import { afterNavigate } from '$app/navigation';
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import { authState } from '#lib/boot/authState.svelte.ts';
	import ConflictNotice from '#lib/components/ConflictNotice.svelte';
	import SettingsSheet from '#lib/components/SettingsSheet.svelte';
	import ShellSwitch from '#lib/components/ShellSwitch.svelte';
	import { applyTextSize, readTextSize } from '#lib/journaler/prefs.ts';
	import { waitingQuestionCount } from '#lib/journaler/questionsBadge.ts';
	import { guardShell } from '#lib/shell/guard.ts';
	import BottomTab from '#lib/shell/BottomTab.svelte';
	import ShellBody from '#lib/shell/ShellBody.svelte';
	import { stickyHeader } from '#lib/shell/stickyHeader.ts';
	import { strings } from '#lib/strings.ts';
	import { db } from '#lib/sync/db.ts';
	import { engine } from '#lib/sync/engine.ts';
	import { getOffered, listPile } from '#lib/sync/prompts.ts';
	import { readAuth } from '#lib/sync/session.ts';

	let { children } = $props();

	/**
	 * Gates the whole shell — a stale bookmark, browser back/forward, or a pasted URL must
	 * never show somebody the Journaler's write button and tab bar when they write nothing
	 * (BACKLOG.md #1, the same gap `admin/+layout.svelte` closed first). Allowed whenever the
	 * signed-in person writes a journal of their own, whatever else they also are — including
	 * a Steward, who may write their own journal (`plans/complete/15 - multi-role-people/`)
	 * and previously could not reach this shell by any route at all.
	 *
	 * `is_steward` is deliberately not consulted. It never protected anything here: being a
	 * Steward is not evidence you do not also write. The check that keeps a non-Steward out of
	 * the administration surface is `routes/admin/+layout.svelte`'s own guard, and that one is
	 * untouched.
	 */
	let allowed = $state(false);

	$effect(() => {
		void guardShell((facts) => facts.has_own_journal).then((ok) => (allowed = ok));
	});

	let settingsOpen = $state(false);
	/**
	 * Whether this writer can also read somebody else's journal. Drives a fifth tab, and it is a
	 * property of the *person*, not of the current screen — so the tab never appears or
	 * disappears between visits (§10). A pure Journaler's four-tab bar is untouched.
	 *
	 * Derived rather than copied at mount: a grant given (or a journal received) while the app is
	 * open now shows up on the next foreground, with no relaunch (`#lib/boot/identity.ts`).
	 */
	const hasGrants = $derived(authState.current?.has_grants ?? false);
	/**
	 * How many questions from the family are waiting. Mirror-derived, so it is right on an
	 * offline boot and clears itself when the elder answers or skips — there is no read-state
	 * to mark and nothing to get stuck.
	 */
	let waiting = $state(0);
	const ownPersonId = $derived(authState.current?.person_id ?? null);
	const ownJournal = $derived(authState.current?.journal_id ?? null);

	async function refreshWaiting(): Promise<void> {
		const journalId = ownJournal;
		if (journalId === null) return;
		const [pile, offered] = await Promise.all([listPile(journalId), getOffered(journalId)]);
		waiting = waitingQuestionCount(offered ? [...pile, offered] : pile, ownPersonId);
	}

	// A background sync can land a question with no tap from the writer — a granddaughter
	// asking while the app is open, or the first pull after a claim. Without this the badge
	// would be whatever the mirror held at mount and would never correct itself, which is the
	// same reason the Questions page and `TodaysQuestion` both subscribe.
	$effect(() =>
		engine.subscribe(() => {
			void refreshWaiting();
		})
	);

	// The badge needs the journal id, which can land after mount — an offline Dexie seed, or a
	// foreground refresh that has just discovered this person writes one.
	$effect(() => {
		if (ownJournal === null) return;
		void refreshWaiting();
	});

	onMount(() => {
		// Apply the stored text size before first paint of any journaler screen, so an elder who
		// chose Larger never sees a flash of small type.
		applyTextSize(readTextSize(), document.documentElement);
		// Seed from Dexie only when the boot path has not published yet — a hard refresh straight
		// into a journaler URL with no connection has no `identity()` answer to read, and the tab
		// bar is the elder's whole map of the app (§2): it must be complete on an offline boot,
		// not one tab short until the network answers.
		void (async () => {
			if (authState.current !== null) return;
			const cached = await readAuth(db);
			// Re-checked *after* the await, not only before it. A Dexie read always crosses a
			// microtask, and the boot path can publish a fresher answer inside that gap — seeding
			// unconditionally would overwrite it with the older cached row, and a tab the elder can
			// already see would disappear again with no action of theirs.
			if (authState.current === null) authState.set(cached);
		})();
	});

	// The sheet's own trash link navigates, and `showModal()` makes everything behind a dialog
	// inert — left open, it would render the trash and then refuse every tap on it. The layout
	// survives navigation within the group, so nothing else would ever close it.
	afterNavigate(() => {
		settingsOpen = false;
	});

	function isActive(path: string): boolean {
		return page.url.pathname === path;
	}
</script>

{#if allowed}
	<!-- `flex-wrap`: at a large OS font scale Search and Settings together are wider than a phone,
	 and a nowrap header pushes them off the right-hand edge — which widens the layout viewport,
	 which drags the fixed tab bar out with it (§6). Wrapping costs a row and keeps every
	 control on screen.

	 `use:stickyHeader`: these controls are the header's whole reason to exist, and a doorway that
	 scrolls off the top of a long journal is one an elder pays for repeatedly (BACKLOG.md #7).
	 The action pins the header only while it and the bottom bar leave half the viewport for
	 content — at 200% font scale on a 390px phone they do not, and it stays in flow. -->
	<header
		class="no-print mx-auto flex w-full max-w-2xl flex-wrap items-center justify-end gap-3 px-4 py-2"
		use:stickyHeader
	>
		<!-- Every other app this person holds, in the header rather than the tab bar — the bar
		 already carries four tabs and a conditional fifth, and a sixth reflows at 200% font scale
		 (docs/UX-AUDIT.md finding #2). `omit={['feed']}` because the Family tab below already goes
		 there and the same destination must not appear twice in one viewport (§19). -->
		<ShellSwitch current="journal" omit={['feed']} />
		<!-- Search lives here rather than in the tab bar. The bar already carries four tabs and a
		 conditional fifth (Family); a sixth would put five-and-a-bit tabs on a 375px screen and
		 would reflow the moment a grant appears, which §8 budgets against and §10 forbids. The
		 writer's own doorway to search is this button and the field on My Journal. -->
		<a
			class="flex min-h-touch items-center rounded-xl border border-neutral-400 px-4"
			href={resolve('/(journaler)/find')}
			data-testid="journaler-search"
		>
			{strings.search.journalerAction}
		</a>
		<button
			type="button"
			class="min-h-touch rounded-xl border border-neutral-400 px-4"
			onclick={() => (settingsOpen = true)}
			data-testid="settings-open"
		>
			{strings.journaler.settings}
		</button>
	</header>

	<ShellBody>
		<ConflictNotice />
		{@render children()}
		{#snippet tabs()}
			<BottomTab
				href={resolve('/(journaler)/home')}
				current={isActive('/home')}
				testid="tab-home"
				label={strings.journaler.tabHome}
			>
				{#snippet icon()}
					<path d="M3 10.5 12 3l9 7.5" />
					<path d="M5 9.5V21h14V9.5" />
				{/snippet}
			</BottomTab>
			<BottomTab
				href={resolve('/(journaler)/write')}
				current={isActive('/write')}
				testid="tab-write"
				label={strings.journaler.tabWrite}
			>
				{#snippet icon()}
					<path d="M12 20h9" />
					<path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z" />
				{/snippet}
			</BottomTab>
			<BottomTab
				href={resolve('/(journaler)/questions')}
				current={isActive('/questions')}
				testid="tab-questions"
				label={strings.journaler.tabQuestions}
			>
				{#snippet icon()}
					<path d="M9.2 9a3 3 0 1 1 4.2 2.7c-.9.4-1.4 1.2-1.4 2.1v.4" />
					<path d="M12 17.5h.01" />
					<circle cx="12" cy="12" r="9.5" />
				{/snippet}
				{#if waiting > 0}
					<!-- Worded for a screen reader, numeric for the eye. A bare numeral beside a
						 word is meaningless when read aloud, and §8's "worded, not icon-only"
						 rule is the same instinct. `aria-hidden` on the numeral so the count is
						 announced once, not twice. -->
					<span
						class="rounded-full bg-neutral-900 px-2 py-0.5 text-base text-white"
						aria-hidden="true"
						data-testid="questions-badge"
					>
						{waiting}
					</span>
					<span class="sr-only">{strings.journaler.questionsWaiting(waiting)}</span>
				{/if}
			</BottomTab>
			<BottomTab
				href={resolve('/(journaler)/journal')}
				current={isActive('/journal')}
				testid="tab-journal"
				label={strings.journaler.tabJournal}
			>
				{#snippet icon()}
					<path d="M4 4.5A2.5 2.5 0 0 1 6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5Z" />
					<path d="M4 17.5A2.5 2.5 0 0 1 6.5 15H20" />
				{/snippet}
			</BottomTab>

			{#if hasGrants}
				<BottomTab
					href={resolve('/(viewer)/feed')}
					current={isActive('/feed')}
					testid="tab-family"
					label={strings.journaler.tabFamily}
				>
					{#snippet icon()}
						<circle cx="9" cy="8" r="3.5" />
						<path d="M3 20c0-3.3 2.7-5.5 6-5.5s6 2.2 6 5.5" />
						<path d="M16 5.2a3.5 3.5 0 0 1 0 5.6" />
						<path d="M18 14.8c1.9.9 3 2.7 3 5.2" />
					{/snippet}
				</BottomTab>
			{/if}
		{/snippet}
	</ShellBody>

	<SettingsSheet open={settingsOpen} onclose={() => (settingsOpen = false)} />
{/if}
