<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { logout } from '$lib/api/auth';
	import { applyTextSize, readTextSize, writeTextSize, type TextSize } from '$lib/journaler/prefs';
	import { db } from '$lib/sync/db';
	import { engine } from '$lib/sync/engine';
	import { wipeMirror } from '$lib/sync/mirror';
	import { strings } from '$lib/strings';

	let { open, onclose }: { open: boolean; onclose: () => void } = $props();

	let dialog = $state<HTMLDialogElement | null>(null);
	let size = $state<TextSize>('normal');
	let refreshing = $state(false);
	let refreshed = $state(false);

	// Drive the native modal from the `open` prop. `showModal()` traps focus and restores it to
	// the trigger when the dialog closes — that satisfies the focus contract for free — and
	// Escape closes it natively, firing the `close` event handled below.
	$effect(() => {
		const el = dialog;
		if (!el) return;
		if (open && !el.open) {
			size = readTextSize();
			el.showModal();
		} else if (!open && el.open) {
			el.close();
		}
	});

	// Autosave everywhere (UX-PRINCIPLES §5): a text-size choice takes effect the instant it is
	// picked. There is no Save button to forget to press.
	function choose(next: TextSize) {
		size = next;
		writeTextSize(next);
		applyTextSize(next, document.documentElement);
	}

	/**
	 * Throw the mirror away and rebuild it from the server.
	 *
	 * This is the operational proof that the mirror is disposable, which is what makes an iOS
	 * storage eviction a non-event rather than a lost memory. Offline it is a no-op that still
	 * reports success: `syncNow()` resolves rather than throwing when the network is gone, and
	 * the mirror refills on the next reconnect.
	 */
	async function refresh(): Promise<void> {
		if (refreshing) return;
		refreshing = true;
		refreshed = false;
		try {
			// Push first. wipeMirror deliberately leaves the outbox alone, but draining it
			// here means the re-pull comes back with this device's own writes already in it,
			// so nothing appears to vanish and reappear.
			await engine.syncNow();
			await wipeMirror(db);
			await engine.syncNow();
			refreshed = true;
		} finally {
			refreshing = false;
		}
	}

	async function signOut() {
		try {
			await logout();
		} catch {
			// Already signed out server-side is the outcome they wanted anyway.
		}
		await goto(resolve('/login'), { replaceState: true });
	}
</script>

<dialog
	bind:this={dialog}
	{onclose}
	data-testid="settings-sheet"
	aria-labelledby="settings-sheet-title"
	class="m-0 mt-auto w-full max-w-2xl rounded-t-2xl p-0 backdrop:bg-black/40 sm:mx-auto sm:mb-auto sm:rounded-2xl"
>
	<div class="p-6">
		<div class="flex items-center justify-between gap-4">
			<h2 id="settings-sheet-title" class="text-2xl font-semibold">{strings.settings.title}</h2>
			<button
				type="button"
				class="min-h-touch rounded-xl border border-neutral-400 px-4"
				onclick={onclose}
				data-testid="settings-close"
			>
				{strings.journaler.close}
			</button>
		</div>

		<section class="mt-6">
			<h3 class="text-lg font-semibold">{strings.settings.textSizeHeading}</h3>
			<p class="mt-1 text-neutral-600">{strings.settings.textSizeExplain}</p>
			<div class="mt-3 flex flex-col gap-1">
				<label class="flex min-h-touch items-center gap-3">
					<input
						type="radio"
						name="text-size"
						checked={size === 'normal'}
						onchange={() => choose('normal')}
						data-testid="text-size-normal"
					/>
					<span>{strings.settings.textSizeNormal}</span>
				</label>
				<label class="flex min-h-touch items-center gap-3">
					<input
						type="radio"
						name="text-size"
						checked={size === 'xl'}
						onchange={() => choose('xl')}
						data-testid="text-size-large"
					/>
					<span>{strings.settings.textSizeLarge}</span>
				</label>
			</div>
		</section>

		<!-- Not a fifth bottom tab: the tab bar is the elder's whole map of the app
			 (UX-PRINCIPLES §2), and this is somewhere they visit once, not somewhere they live. -->
		<section class="mt-6">
			<h3 class="text-lg font-semibold">{strings.facts.title}</h3>
			<p class="mt-1 text-neutral-600">{strings.facts.intro}</p>
			<a
				class="mt-2 inline-flex min-h-touch items-center underline"
				href={resolve('/about')}
				data-testid="settings-about-link"
			>
				{strings.journaler.aboutYou}
			</a>
		</section>

		<section class="mt-6">
			<h3 class="text-lg font-semibold">{strings.settings.trashHeading}</h3>
			<p class="mt-1 text-neutral-600">{strings.settings.trashExplain}</p>
			<a
				class="mt-2 inline-flex min-h-touch items-center underline"
				href="{resolve('/journal')}?view=trash"
				data-testid="settings-trash-link"
			>
				{strings.settings.trashOpen}
			</a>
		</section>

		<section class="mt-6">
			<h3 class="text-lg font-semibold">{strings.settings.refreshHeading}</h3>
			<p class="mt-1 text-neutral-600">{strings.settings.refreshExplain}</p>
			<button
				type="button"
				class="mt-2 min-h-touch rounded-xl border border-neutral-400 px-4"
				disabled={refreshing}
				onclick={refresh}
				data-testid="settings-refresh"
			>
				{refreshing ? strings.settings.refreshWorking : strings.settings.refresh}
			</button>
			{#if refreshed}
				<p class="mt-2 text-neutral-700" role="status" data-testid="settings-refresh-done">
					{strings.settings.refreshDone}
				</p>
			{/if}
		</section>

		<section class="mt-6">
			<a
				class="mt-2 inline-flex min-h-touch items-center underline"
				href={resolve('/export')}
				data-testid="settings-export-link"
			>
				{strings.exportArchive.settingsLink}
			</a>
		</section>

		<button
			type="button"
			class="mt-8 min-h-touch w-full rounded-xl border border-neutral-400"
			onclick={signOut}
			data-testid="settings-sign-out"
		>
			{strings.journaler.signOut}
		</button>
	</div>
</dialog>
