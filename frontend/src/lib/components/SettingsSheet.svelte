<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { logout, saveMyEmail } from '#lib/api/auth.ts';
	import { ApiError } from '#lib/api/client.ts';
	import { fetchMyPrefs, saveMyPrefs } from '#lib/api/prefs.ts';
	import {
		applyTextSize,
		readTextSize,
		writeTextSize,
		type TextSize
	} from '#lib/journaler/prefs.ts';
	import { db } from '#lib/sync/db.ts';
	import { engine } from '#lib/sync/engine.ts';
	import { wipeMirror } from '#lib/sync/mirror.ts';
	import { readAuth } from '#lib/sync/session.ts';
	import { strings } from '#lib/strings.ts';
	import PasswordField from '#lib/components/PasswordField.svelte';

	let { open, onclose }: { open: boolean; onclose: () => void } = $props();

	let dialog = $state<HTMLDialogElement | null>(null);
	let size = $state<TextSize>('normal');
	let refreshing = $state(false);
	let refreshed = $state(false);

	let email = $state('');
	let savedEmail = $state('');
	let emailPassword = $state('');
	let savingEmail = $state(false);
	let signingOut = $state(false);
	let notifyNudge = $state(false);
	let notifyDigest = $state(false);
	let notifyAnswered = $state(false);
	let notifyAsked = $state(false);
	/** Whether this person writes a journal of their own — a pure Viewer is never nudged, and
	 * a toggle that does nothing is worse than no toggle. */
	let hasOwnJournal = $state(false);
	/** Only a Steward has a password to sign back in with (`Person.password_hash` is
	 * Steward-only) — offering "Sign out" to anyone else would strand them on `/login`,
	 * the one screen UX-PRINCIPLES §15 says an elder must never see. */
	let isSteward = $state(false);
	let notifyError = $state('');

	function errorMessage(caught: unknown): string {
		if (caught instanceof ApiError)
			return caught.status === 0 ? strings.errors.offline : caught.detail;
		return strings.errors.generic;
	}

	/** Fired only while the dialog is open — a signed-out render must not fire an
	 * authenticated request. */
	async function loadPrefs() {
		notifyError = '';
		// A local IndexedDB read, not a request — resolved separately from `fetchMyPrefs`
		// below so a slow network does not also delay whether the journal-only sections
		// (About you, Trash, Export) show up, the same pattern the Journaler shell's own
		// Family tab uses for `hasGrants`.
		void readAuth(db).then((auth) => {
			hasOwnJournal = (auth?.journal_id ?? null) !== null;
			isSteward = auth?.is_steward ?? false;
		});
		try {
			const prefs = await fetchMyPrefs();
			email = prefs.email ?? '';
			savedEmail = email;
			notifyNudge = prefs.nudge;
			notifyDigest = prefs.digest;
			notifyAnswered = prefs.answered;
			notifyAsked = prefs.asked;
		} catch (caught) {
			notifyError = errorMessage(caught);
		}
	}

	async function saveEmail() {
		notifyError = '';
		try {
			await saveMyEmail(email.trim() === '' ? null : email.trim());
		} catch (caught) {
			notifyError = errorMessage(caught);
		}
	}

	/**
	 * A Steward's email change needs their password, because `/forgot` mails that address.
	 * The Steward is the tech-comfortable role, so an explicit save here does not break the
	 * elder-facing autosave rule (UX-PRINCIPLES §5).
	 */
	async function saveStewardEmail() {
		notifyError = '';
		const value = email.trim();
		savingEmail = true;
		try {
			await saveMyEmail(value === '' ? null : value, emailPassword);
			savedEmail = value;
			emailPassword = '';
		} catch (caught) {
			notifyError = errorMessage(caught);
		} finally {
			savingEmail = false;
		}
	}

	async function toggleNotify(kind: 'nudge' | 'digest' | 'answered' | 'asked', value: boolean) {
		notifyError = '';
		try {
			await saveMyPrefs({ [kind]: value });
		} catch (caught) {
			notifyError = errorMessage(caught);
		}
	}

	// Drive the native modal from the `open` prop. `showModal()` traps focus and restores it to
	// the trigger when the dialog closes — that satisfies the focus contract for free — and
	// Escape closes it natively, firing the `close` event handled below.
	$effect(() => {
		const el = dialog;
		if (!el) return;
		if (open && !el.open) {
			size = readTextSize();
			el.showModal();
			void loadPrefs();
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
		if (signingOut) return;
		signingOut = true;
		try {
			try {
				await logout();
			} catch {
				// Already signed out server-side is the outcome they wanted anyway.
			}
			await goto(resolve('/login'), { replaceState: true });
		} finally {
			signingOut = false;
		}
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

		<section class="mt-6">
			<h3 class="text-lg font-semibold">{strings.settings.notifyHeading}</h3>
			<label class="mt-3 flex flex-col gap-1">
				<span>{strings.join.emailLabel}</span>
				<input
					class="min-h-touch w-full rounded-xl border border-neutral-400 px-4 text-lg"
					type="email"
					autocomplete="email"
					bind:value={email}
					onchange={isSteward ? undefined : saveEmail}
					data-testid="settings-email"
				/>
			</label>
			{#if isSteward && email.trim() !== savedEmail}
				<div class="mt-3 flex flex-col gap-3">
					<PasswordField
						label={strings.settings.emailPasswordLabel}
						bind:value={emailPassword}
						autocomplete="current-password"
						testid="settings-email-password"
					/>
					<button
						type="button"
						class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg disabled:opacity-60"
						onclick={saveStewardEmail}
						disabled={savingEmail}
						data-busy={savingEmail ? '' : undefined}
						data-testid="settings-email-save"
					>
						{savingEmail ? strings.busy.saving : strings.settings.emailSave}
					</button>
				</div>
			{/if}
			{#if email.trim() === ''}
				<p class="mt-2 text-neutral-600">{strings.settings.notifyNeedsEmail}</p>
			{/if}
			<div class="mt-3 flex flex-col gap-1">
				{#if hasOwnJournal}
					<label class="flex min-h-touch items-center gap-3">
						<input
							type="checkbox"
							checked={notifyNudge}
							disabled={email.trim() === ''}
							onchange={(event) => {
								notifyNudge = event.currentTarget.checked;
								void toggleNotify('nudge', notifyNudge);
							}}
							data-testid="settings-notify-nudge"
						/>
						<span>{strings.settings.notifyNudges}</span>
					</label>
					<label class="flex min-h-touch items-center gap-3">
						<input
							type="checkbox"
							checked={notifyAsked}
							disabled={email.trim() === ''}
							onchange={(event) => {
								notifyAsked = event.currentTarget.checked;
								void toggleNotify('asked', notifyAsked);
							}}
							data-testid="settings-notify-asked"
						/>
						<span>{strings.settings.notifyAsked}</span>
					</label>
				{/if}
				<label class="flex min-h-touch items-center gap-3">
					<input
						type="checkbox"
						checked={notifyDigest}
						disabled={email.trim() === ''}
						onchange={(event) => {
							notifyDigest = event.currentTarget.checked;
							void toggleNotify('digest', notifyDigest);
						}}
						data-testid="settings-notify-digest"
					/>
					<span>{strings.settings.notifyDigest}</span>
				</label>
				<label class="flex min-h-touch items-center gap-3">
					<input
						type="checkbox"
						checked={notifyAnswered}
						disabled={email.trim() === ''}
						onchange={(event) => {
							notifyAnswered = event.currentTarget.checked;
							void toggleNotify('answered', notifyAnswered);
						}}
						data-testid="settings-notify-answered"
					/>
					<span>{strings.settings.notifyAnswers}</span>
				</label>
			</div>
			{#if notifyError}
				<p class="mt-2 text-neutral-700" data-testid="settings-notify-error">{notifyError}</p>
			{/if}
		</section>

		<!-- Not a fifth bottom tab: the tab bar is the elder's whole map of the app
			 (UX-PRINCIPLES §2), and this is somewhere they visit once, not somewhere they live.
			 Both this and Trash below are gated on `hasOwnJournal`: their targets (`/about`,
			 `/journal`) live under the `(journaler)` route group, and a pure Viewer following
			 either link would be a dead end (UX-PRINCIPLES §7) rather than a shortcut. -->
		{#if hasOwnJournal}
			<section class="mt-6">
				<h3 class="text-lg font-semibold">{strings.facts.title}</h3>
				<p class="mt-1 text-neutral-600">{strings.facts.intro}</p>
				<a
					class="mt-2 inline-flex min-h-touch items-center underline"
					href={resolve('/(journaler)/about')}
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
					href={resolve('/(journaler)/journal?view=trash')}
					data-testid="settings-trash-link"
				>
					{strings.settings.trashOpen}
				</a>
			</section>
		{/if}

		<section class="mt-6">
			<h3 class="text-lg font-semibold">{strings.settings.refreshHeading}</h3>
			<p class="mt-1 text-neutral-600">{strings.settings.refreshExplain}</p>
			<button
				type="button"
				class="mt-2 min-h-touch rounded-xl border border-neutral-400 px-4"
				disabled={refreshing}
				onclick={refresh}
				data-busy={refreshing ? '' : undefined}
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
			<h3 class="text-lg font-semibold">{strings.about.heading}</h3>
			<p class="mt-1 text-neutral-600">{strings.about.settingsExplain}</p>
			<a
				class="mt-2 inline-flex min-h-touch items-center underline"
				href={resolve('/about-evertold')}
				data-testid="settings-about-evertold-link"
			>
				{strings.about.openLink}
			</a>
		</section>

		{#if hasOwnJournal}
			<section class="mt-6">
				<a
					class="mt-2 inline-flex min-h-touch items-center underline"
					href={resolve('/(journaler)/export')}
					data-testid="settings-export-link"
				>
					{strings.exportArchive.settingsLink}
				</a>
			</section>
		{/if}

		{#if isSteward}
			<button
				type="button"
				class="mt-8 min-h-touch w-full rounded-xl border border-neutral-400 disabled:opacity-60"
				onclick={signOut}
				disabled={signingOut}
				data-busy={signingOut ? '' : undefined}
				data-testid="settings-sign-out"
			>
				{signingOut ? strings.busy.signingOut : strings.journaler.signOut}
			</button>
		{/if}
	</div>
</dialog>
