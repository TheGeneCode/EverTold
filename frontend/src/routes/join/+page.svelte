<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { ApiError } from '#lib/api/client.ts';
	import { claim, saveMyEmail, type ClaimResult } from '#lib/api/auth.ts';
	import { rememberClaimIntent } from '#lib/boot/claimIntent.ts';
	import { strings } from '#lib/strings.ts';

	type Phase = 'working' | 'steward' | 'journaler' | 'viewer' | 'unusable' | 'missing';

	let phase = $state<Phase>('working');
	let result = $state<ClaimResult | null>(null);
	let stewardName = $state('the person who set this up');
	let email = $state('');
	/** Which button is taking the visitor into the app; '' while none is. */
	let leaving = $state<'' | 'open' | 'save'>('');
	let started = false;

	$effect(() => {
		if (started) return;
		started = true;

		const token = location.hash.startsWith('#') ? location.hash.slice(1) : '';
		// Drop the token from the URL and from history before anything else can read it: a
		// shared screenshot or a back-button press must not resurrect a live credential.
		history.replaceState(null, '', location.pathname);

		if (!token) {
			phase = 'missing';
			return;
		}

		claim(token)
			.then((claimed) => {
				result = claimed;
				stewardName = claimed.steward_name;
				phase = claimed.role;
			})
			.catch((caught) => {
				// Used, expired, and unknown all arrive here as one 400 — there is nothing to
				// tell apart and nothing to retry, so every failure shows the same kind page.
				if (caught instanceof ApiError) {
					const body = caught.body as { steward_name?: string } | null;
					if (body?.steward_name) stewardName = body.steward_name;
				}
				phase = 'unusable';
			});
	});

	async function keepEmail() {
		if (leaving !== '') return;
		leaving = 'save';
		try {
			await saveMyEmail(email.trim() === '' ? null : email.trim());
		} catch {
			// Never block someone from their journal over an optional field.
		}
		await leaveForApp('save');
	}

	/**
	 * Leave for the app, carrying what this link was for. All four exits go through here: the
	 * greeting above has already named the destination, and which button somebody presses must
	 * not change it.
	 */
	async function leaveForApp(step: 'open' | 'save' = 'open'): Promise<void> {
		leaving = step;
		try {
			if (result !== null) rememberClaimIntent(result.role);
			await goto(resolve('/'));
		} finally {
			leaving = '';
		}
	}
</script>

<svelte:head><title>{strings.titles.join}</title></svelte:head>

<main class="mx-auto flex min-h-screen max-w-xl flex-col justify-center gap-6 p-6">
	{#if phase === 'working'}
		<p data-testid="join-working" data-busy>{strings.join.working}</p>
	{:else if phase === 'steward' && result}
		<h1 class="text-2xl font-semibold" data-testid="join-greeting">
			{strings.join.stewardGreeting(result.person_name)}
		</h1>
		<p>{strings.join.stewardBody}</p>
		<button
			class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
			onclick={() => void leaveForApp()}
			disabled={leaving !== ''}
			data-busy={leaving === 'open' ? '' : undefined}
			data-testid="join-action"
		>
			{leaving === 'open' ? strings.busy.working : strings.join.stewardAction}
		</button>
	{:else if phase === 'journaler' && result}
		<h1 class="text-2xl font-semibold" data-testid="join-greeting">
			{result.returning
				? strings.join.journalerReturningGreeting(result.person_name)
				: strings.join.journalerGreeting(result.person_name)}
		</h1>
		<p>{result.returning ? strings.join.journalerReturningBody : strings.join.journalerBody}</p>
		<button
			class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
			onclick={() => void leaveForApp()}
			disabled={leaving !== ''}
			data-busy={leaving === 'open' ? '' : undefined}
			data-testid="join-action"
		>
			{leaving === 'open' ? strings.busy.working : strings.join.journalerAction}
		</button>
	{:else if phase === 'viewer' && result}
		<h1 class="text-2xl font-semibold" data-testid="join-greeting">
			{result.returning
				? strings.join.viewerReturningGreeting(result.journaler_name ?? result.journal_title)
				: strings.join.viewerGreeting(result.journaler_name ?? result.journal_title)}
		</h1>
		<p>{result.returning ? strings.join.viewerReturningBody : strings.join.viewerBody}</p>

		<label class="flex flex-col gap-2">
			<span>{strings.join.emailPrompt}</span>
			<span class="text-neutral-700">{strings.join.emailLabel}</span>
			<input
				class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
				type="email"
				autocomplete="email"
				bind:value={email}
				data-testid="join-email"
			/>
		</label>

		<!-- Skipping is exactly as prominent as saving: email is never required. -->
		<div class="flex flex-col gap-3">
			<button
				class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
				onclick={keepEmail}
				disabled={leaving !== ''}
				data-busy={leaving === 'save' ? '' : undefined}
				data-testid="join-email-save"
			>
				{leaving === 'save' ? strings.busy.saving : strings.join.emailSave}
			</button>
			<button
				class="min-h-touch-lg w-full rounded-xl border border-neutral-400 text-lg disabled:opacity-60"
				onclick={() => void leaveForApp()}
				disabled={leaving !== ''}
				data-busy={leaving === 'open' ? '' : undefined}
				data-testid="join-email-skip"
			>
				{leaving === 'open' ? strings.busy.working : strings.join.emailSkip}
			</button>
		</div>
	{:else if phase === 'missing'}
		<h1 class="text-2xl font-semibold" data-testid="join-unusable">
			{strings.join.missingToken}
		</h1>
	{:else}
		<h1 class="text-2xl font-semibold" data-testid="join-unusable">
			{strings.join.unusableTitle}
		</h1>
		<p>{strings.join.unusableBody(stewardName)}</p>
	{/if}

	<footer class="text-neutral-700">{strings.errors.needHelp(stewardName)}</footer>
</main>
