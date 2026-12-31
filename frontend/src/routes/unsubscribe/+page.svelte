<script lang="ts">
	// The token rides in the URL fragment, exactly like /join — it never reaches an access
	// log, a proxy log, or a `Referer` header (see backend/src/evertold/mail/links.py::
	// unsubscribe_url). `kind` — which toggle to flip — is not a secret, so it travels in the
	// query string instead.
	import { page } from '$app/state';
	import { fetchAuthStatus } from '#lib/api/auth.ts';
	import { saveMyPrefs, type NotificationPrefs } from '#lib/api/prefs.ts';
	import { applyUnsubscribe } from '#lib/api/unsubscribe.ts';
	import { strings } from '#lib/strings.ts';

	type Phase = 'working' | 'done' | 'failed';
	type ToggleKind = 'nudge' | 'digest' | 'answered' | 'asked' | 'all';

	let phase = $state<Phase>('working');
	let signedIn = $state(false);
	let resubscribed = $state(false);
	let resubscribing = $state(false);
	let kind: ToggleKind = 'all';
	let started = false;

	function reenablePatch(
		k: ToggleKind
	): Partial<Pick<NotificationPrefs, 'nudge' | 'digest' | 'answered' | 'asked'>> {
		return k === 'all' ? { nudge: true, digest: true, answered: true, asked: true } : { [k]: true };
	}

	$effect(() => {
		// `started`, not `phase`: an effect re-run must not fire the POST a second time even
		// before the first call has resolved.
		if (started) return;
		started = true;

		const rawKind = page.url.searchParams.get('kind');
		kind =
			rawKind === 'nudge' || rawKind === 'digest' || rawKind === 'answered' || rawKind === 'asked'
				? rawKind
				: 'all';
		const token = location.hash.startsWith('#') ? location.hash.slice(1) : '';

		applyUnsubscribe(token, kind)
			.then((result) => {
				phase = result.ok ? 'done' : 'failed';
			})
			.catch(() => {
				phase = 'failed';
			});

		// Independent of the unsubscribe call above: whether to offer "keep sending these"
		// depends only on whether this browser happens to have a session, never on the token.
		fetchAuthStatus()
			.then((status) => {
				signedIn = status.signed_in;
			})
			.catch(() => {
				// No session is the safe default if the status check itself fails.
			});
	});

	async function resubscribe() {
		if (resubscribing) return;
		resubscribing = true;
		try {
			await saveMyPrefs(reenablePatch(kind));
			resubscribed = true;
		} catch {
			// Nothing here is destructive enough to need its own error line — the quiet
			// "you can also change this in Settings" route stays available either way.
		} finally {
			resubscribing = false;
		}
	}
</script>

<svelte:head><title>{strings.titles.unsubscribe}</title></svelte:head>

<main class="mx-auto flex min-h-screen max-w-xl flex-col justify-center gap-6 p-6">
	<!-- Outside the phase blocks so the screen has its one heading from the first paint,
		 whatever the token turns out to be (UX-PRINCIPLES §20; asserted by a11y.spec.ts's
		 "one main, one h1" sweep). Deliberately impersonal for the same reason the confirmation
		 below is: an email gets forwarded, and a stranger opening this link must not learn
		 whose it was. -->
	<h1 class="text-2xl font-semibold">{strings.unsubscribe.title}</h1>

	{#if phase === 'working'}
		<p data-testid="unsubscribe-working" data-busy>{strings.unsubscribe.working}</p>
	{:else if phase === 'done'}
		<div class="flex flex-col gap-4" data-testid="unsubscribe-done">
			<!-- Never name the person or the address here: an email gets forwarded, and a
				 stranger opening this link must not learn whose it was. If you are here to
				 "personalize" this message, that is exactly the leak this comment exists to
				 stop — don't. -->
			<p class="text-lg">{strings.unsubscribe.done}</p>
			{#if resubscribed}
				<p>{strings.unsubscribe.resubscribed}</p>
			{:else if signedIn}
				<button
					type="button"
					class="min-h-touch-lg w-full rounded-xl border border-neutral-400 text-lg disabled:opacity-60"
					onclick={resubscribe}
					disabled={resubscribing}
					data-busy={resubscribing ? '' : undefined}
					data-testid="unsubscribe-resubscribe"
				>
					{resubscribing ? strings.busy.saving : strings.unsubscribe.resubscribe}
				</button>
			{:else}
				<p class="text-neutral-700">{strings.unsubscribe.signedOutHint}</p>
			{/if}
		</div>
	{:else}
		<p data-testid="unsubscribe-failed">{strings.unsubscribe.failed}</p>
	{/if}
</main>
