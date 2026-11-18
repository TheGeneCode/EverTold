<script lang="ts">
	import { onMount } from 'svelte';
	import { afterNavigate } from '$app/navigation';
	import { resolve } from '$app/paths';
	import {
		listNotifications,
		markAllNotificationsRead,
		markNotificationRead,
		type Notification
	} from '#lib/api/notifications.ts';
	import { strings } from '#lib/strings.ts';

	/**
	 * What is new for a Viewer: the questions they asked that have since been answered.
	 *
	 * Online-only and uncached, deliberately. A notification is a claim that something is
	 * readable *right now*, and the server re-checks that on every call — a cached bell would be
	 * a cached permission decision, the exact second source of truth the service worker's "never
	 * cache /api" rule exists to prevent. With no signal the bell renders with no count rather
	 * than with a zero or an error (§13: quiet failure), because "nothing new" and "we could not
	 * ask" are different things and only one of them is worth saying.
	 */

	let notifications = $state<Notification[]>([]);
	let open = $state(false);
	let dialog = $state<HTMLDialogElement | null>(null);

	const unread = $derived(notifications.filter((item) => item.read_at === null).length);

	async function load(): Promise<void> {
		try {
			notifications = (await listNotifications()).items;
		} catch {
			// Nothing said, nothing cleared: whatever was last fetched stays on screen rather
			// than blanking under a reader who has the panel open.
		}
	}

	onMount(() => {
		void load();
		// The same trigger the sync engine uses: a phone coming out of a pocket is when a stale
		// bell matters, and polling an elder's data connection for this would not earn its cost.
		const refresh = (): void => {
			if (document.visibilityState === 'visible') void load();
		};
		document.addEventListener('visibilitychange', refresh);
		return () => document.removeEventListener('visibilitychange', refresh);
	});

	// `showModal()` makes everything behind the dialog inert, so a panel left open would render
	// the destination and then refuse every tap on it — the same reason the journaler shell
	// closes its settings sheet after a navigation.
	afterNavigate(() => {
		open = false;
	});

	$effect(() => {
		const el = dialog;
		if (!el) return;
		if (open && !el.open) el.showModal();
		else if (!open && el.open) el.close();
	});

	/**
	 * Opening an answer marks it read, but never blocks the navigation on the server agreeing:
	 * the link is an ordinary `<a>`, and a failed mark simply leaves the bell to correct itself
	 * on the next fetch.
	 */
	function openAnswer(id: string): void {
		notifications = notifications.map((item) =>
			item.id === id ? { ...item, read_at: new Date().toISOString() } : item
		);
		void markNotificationRead(id).catch(() => {});
	}

	async function markAll(): Promise<void> {
		const now = new Date().toISOString();
		notifications = notifications.map((item) => ({ ...item, read_at: item.read_at ?? now }));
		try {
			await markAllNotificationsRead();
		} catch {
			// Optimistic and quiet: the next successful fetch is what corrects this.
		}
	}
</script>

<button
	type="button"
	class="flex min-h-touch items-center gap-2 rounded-xl border border-neutral-400 px-4"
	onclick={() => (open = true)}
	data-testid="bell-open"
>
	<!-- Worded, not icon-only (§8). The icon is decoration beside the label, never instead of it. -->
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
		<path d="M6 9a6 6 0 0 1 12 0c0 5 2 6 2 6H4s2-1 2-6" />
		<path d="M10.5 19a1.8 1.8 0 0 0 3 0" />
	</svg>
	<span>{strings.viewer.bellLabel}</span>
	{#if unread > 0}
		<span
			class="rounded-full bg-neutral-900 px-2 py-0.5 text-base text-white"
			data-testid="bell-count"
		>
			{unread}
		</span>
	{/if}
</button>

<dialog
	bind:this={dialog}
	onclose={() => (open = false)}
	data-testid="bell-panel"
	aria-labelledby="bell-panel-title"
	class="m-0 mt-auto w-full max-w-2xl rounded-t-2xl p-0 backdrop:bg-black/40 sm:mx-auto sm:mb-auto sm:rounded-2xl"
>
	<div class="p-6">
		<div class="flex items-center justify-between gap-4">
			<h2 id="bell-panel-title" class="text-2xl font-semibold">{strings.viewer.bellLabel}</h2>
			<button
				type="button"
				class="min-h-touch rounded-xl border border-neutral-400 px-4"
				onclick={() => (open = false)}
				data-testid="bell-close"
			>
				{strings.journaler.close}
			</button>
		</div>

		{#if notifications.length === 0}
			<!-- §18: an empty panel says nothing; this says what is true. -->
			<p class="mt-6 text-lg" data-testid="bell-empty">{strings.viewer.bellEmpty}</p>
		{:else}
			<ul class="mt-6 flex flex-col gap-4" data-testid="bell-list">
				{#each notifications as item (item.id)}
					<li>
						{#if item.entry_id}
							<a
								class="flex min-h-touch-lg w-full flex-col justify-center rounded-2xl border border-neutral-300 p-4"
								href={resolve('/(viewer)/read/[id]', { id: item.entry_id })}
								onclick={() => openAnswer(item.id)}
								data-testid="bell-item"
							>
								<span class="text-lg">
									{strings.viewer.bellAnswered(item.journaler_display_name)}
								</span>
								{#if item.entry_title}
									<span class="mt-1 text-neutral-700">{item.entry_title}</span>
								{/if}
							</a>
						{:else}
							<!-- An `asked` row. It belongs to somebody who *writes* this journal, so it
								 only ever appears here for a Journaler who also reads (see
								 `plans/multi-role-people/`). `/questions` lives in the other shell —
								 crossing is legitimate and already established by `ShellSwitch`. -->
							<a
								class="flex min-h-touch-lg w-full flex-col justify-center rounded-2xl border border-neutral-300 p-4"
								href={resolve('/(journaler)/questions')}
								onclick={() => openAnswer(item.id)}
								data-testid="bell-item"
							>
								<span class="text-lg">
									{strings.viewer.bellAsked(item.asker_display_name ?? '')}
								</span>
								{#if item.prompt_text}
									<span class="mt-1 text-neutral-700">{item.prompt_text}</span>
								{/if}
							</a>
						{/if}
					</li>
				{/each}
			</ul>

			<button
				type="button"
				class="mt-6 min-h-touch w-full rounded-xl border border-neutral-400"
				onclick={markAll}
				data-testid="bell-mark-all"
			>
				{strings.viewer.bellMarkAll}
			</button>
		{/if}
	</div>
</dialog>
