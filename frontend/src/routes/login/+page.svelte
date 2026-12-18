<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { ApiError } from '#lib/api/client.ts';
	import { login } from '#lib/api/auth.ts';
	import { listJournals } from '#lib/api/journals.ts';
	import { authState } from '#lib/boot/authState.svelte.ts';
	import { cachedAuthFrom } from '#lib/boot/identity.ts';
	import { LANDING_ROUTE_ID, decideLandingRoute, type LandingRoute } from '#lib/session.ts';
	import { db } from '#lib/sync/db.ts';
	import { adoptIdentity, rememberAuth } from '#lib/sync/session.ts';
	import { strings } from '#lib/strings.ts';
	import PasswordField from '#lib/components/PasswordField.svelte';

	let displayName = $state('');
	let password = $state('');
	let working = $state(false);
	let error = $state('');

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		working = true;
		error = '';
		try {
			const person = await login({ display_name: displayName, password });
			// Signing out is a client-side `goto('/login')`, so the boot gate — the other place
			// that adopts an identity — does not run again on the way here. Without this hand-over
			// the sync engine, already started and still running, would take the next person's
			// first pull with the last person's cursor. Awaited before navigating for the same
			// reason: the screen we are about to open reads the mirror.
			await adoptIdentity(db, person.id);
			// Only a Steward ever reaches this form (UX-PRINCIPLES §15: no elder types a
			// password), but a Steward who also writes or reads is exactly who
			// `default_surface` exists for — routing here through the same `decideLandingRoute`
			// the root page uses is what makes their chosen surface win on this path too, not
			// just on a fresh `/` boot.
			//
			// A separate try/catch: `login` and `adoptIdentity` above have already succeeded, so
			// this person IS signed in. A `listJournals` failure here (a dropped connection, a
			// slow server) must not be indistinguishable from a wrong password — the outer catch
			// would paint a login-failure banner over somebody who is, in fact, already
			// authenticated, and strand them on `/login` with no way forward. `/admin` is always
			// a safe fallback for a Steward; that shell's own guard re-validates from there.
			let landing: LandingRoute = '/admin';
			try {
				const journals = await listJournals();
				// Publish what we just fetched. This path never runs `identity()` — it is the gap
				// `shell/guard.ts` names — so without this the admin shell's own header has no facts
				// to derive its cross-links from, and a Steward who also writes or reads would land
				// on a screen with no way onward. Same two answers, no extra request.
				const auth = cachedAuthFrom({ setup_complete: true, signed_in: true }, person, journals);
				await rememberAuth(db, auth);
				authState.set(auth);
				landing = decideLandingRoute(person, journals);
			} catch {
				// Signed in either way — see above.
			}
			await goto(resolve(LANDING_ROUTE_ID[landing]), { replaceState: true });
		} catch (caught) {
			if (caught instanceof ApiError) {
				// 401 gets our own copy so the wording stays warm and identical for a wrong
				// name and a wrong password; anything else shows what the server said.
				error = caught.status === 401 ? strings.login.failed : caught.detail;
			} else {
				error = strings.errors.generic;
			}
		} finally {
			working = false;
		}
	}
</script>

<svelte:head><title>{strings.titles.login}</title></svelte:head>

<main class="mx-auto flex min-h-screen max-w-xl flex-col justify-center gap-6 p-6">
	<h1 class="text-2xl font-semibold">{strings.login.title}</h1>

	<form class="flex flex-col gap-5" onsubmit={submit}>
		<label class="flex flex-col gap-2">
			<span>{strings.login.nameLabel}</span>
			<input
				class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
				type="text"
				autocomplete="username"
				bind:value={displayName}
				data-testid="login-name"
				required
			/>
		</label>

		<PasswordField
			label={strings.login.passwordLabel}
			bind:value={password}
			autocomplete="current-password"
			testid="login-password"
		/>

		{#if error}
			<p data-testid="auth-error">{error}</p>
		{/if}

		<button
			class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
			type="submit"
			disabled={working}
			data-testid="login-submit"
		>
			{working ? strings.login.working : strings.login.submit}
		</button>
	</form>

	<a
		class="flex min-h-touch items-center justify-center text-neutral-700 underline"
		href={resolve('/forgot-password')}
		data-testid="login-forgot-link"
	>
		{strings.login.forgotLink}
	</a>
	<a
		class="flex min-h-touch items-center justify-center text-neutral-700 underline"
		href={resolve('/about-evertold')}
		data-testid="login-about-evertold-link"
	>
		{strings.about.openLink}
	</a>
</main>
