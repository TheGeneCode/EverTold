<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { ApiError } from '#lib/api/client.ts';
	import { resetPassword } from '#lib/api/auth.ts';
	import { strings } from '#lib/strings.ts';
	import { db } from '#lib/sync/db.ts';
	import { adoptIdentity } from '#lib/sync/session.ts';
	import PasswordField from '#lib/components/PasswordField.svelte';
	import FieldError from '#lib/components/FieldError.svelte';
	import {
		MIN_PASSWORD_LENGTH,
		newPasswordError,
		hasErrors,
		focusFirstInvalid,
		type FieldErrors
	} from '#lib/forms/validation.ts';

	type Phase = 'working' | 'form' | 'done' | 'missing' | 'unusable';

	let phase = $state<Phase>('working');
	let token = $state('');
	let password = $state('');
	let submitting = $state(false);
	let error = $state('');
	let started = false;
	let attempted = $state(false);

	const errors = $derived<FieldErrors<'password'>>(
		attempted ? { password: newPasswordError(password) } : {}
	);

	$effect(() => {
		if (started) return;
		started = true;

		const raw = location.hash.startsWith('#') ? location.hash.slice(1) : '';
		// Drop the token from the URL and from history before anything else can read it — the
		// same rule `/join` follows: a shared screenshot or a back-button press must not
		// resurrect a live credential.
		history.replaceState(null, '', location.pathname);

		if (!raw) {
			phase = 'missing';
			return;
		}
		token = raw;
		phase = 'form';
	});

	async function submit(event: SubmitEvent) {
		// Captured before any await: `currentTarget` is null afterwards.
		const form = event.currentTarget as HTMLFormElement;
		event.preventDefault();
		attempted = true;
		if (hasErrors(errors)) {
			await focusFirstInvalid(form);
			return;
		}
		submitting = true;
		error = '';
		try {
			const person = await resetPassword({ token, password });
			// Same hand-off `/login` performs: adopt the identity before the sync engine takes
			// its first pull under the new person.
			await adoptIdentity(db, person.id);
			phase = 'done';
			await goto(resolve('/admin'), { replaceState: true });
		} catch (caught) {
			// Unknown, used, expired, wrong-purpose, and no-longer-eligible are one outcome on
			// the backend (`_RESET_UNUSABLE`) — this screen adds no distinctions of its own.
			if (caught instanceof ApiError && caught.status === 400) {
				phase = 'unusable';
			} else if (caught instanceof ApiError && caught.status === 422) {
				// Defence in depth: the client check above should have caught this; it only
				// reaches the server if the two length rules ever drift apart.
				phase = 'form';
				error = strings.formErrors.passwordTooShort([...password].length, MIN_PASSWORD_LENGTH);
			} else {
				// Covers both a failed resetPassword/adoptIdentity and a failed goto after a
				// successful reset — either way `phase` must land back on 'form' so the error
				// actually renders instead of leaving the 'done' phase's redirect-in-flight
				// screen stuck with no branch to show it.
				phase = 'form';
				error = strings.errors.generic;
			}
		} finally {
			submitting = false;
		}
	}
</script>

<svelte:head><title>{strings.titles.resetPassword}</title></svelte:head>

<main class="mx-auto flex min-h-screen max-w-xl flex-col justify-center gap-6 p-6">
	{#if phase === 'working' || phase === 'done'}
		<p data-testid="reset-working" data-busy>{strings.errors.loading}</p>
	{:else if phase === 'form'}
		<h1 class="text-2xl font-semibold">{strings.resetPassword.title}</h1>

		<form class="flex flex-col gap-5" onsubmit={submit} novalidate>
			<PasswordField
				label={strings.resetPassword.passwordLabel}
				bind:value={password}
				autocomplete="new-password"
				testid="reset-password"
				hint={strings.resetPassword.passwordHint}
				error={errors.password}
			/>

			{#if error}
				<FieldError testid="reset-error" message={error} />
			{/if}

			<button
				class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
				type="submit"
				disabled={submitting}
				data-busy={submitting ? '' : undefined}
				data-testid="reset-submit"
			>
				{submitting ? strings.resetPassword.working : strings.resetPassword.submit}
			</button>
		</form>
	{:else if phase === 'missing'}
		<h1 class="text-2xl font-semibold" data-testid="reset-unusable">
			{strings.resetPassword.missingToken}
		</h1>
		<a
			class="flex min-h-touch items-center underline"
			href={resolve('/forgot-password')}
			data-testid="reset-request-new"
		>
			{strings.resetPassword.requestNewLink}
		</a>
	{:else if phase === 'unusable'}
		<h1 class="text-2xl font-semibold" data-testid="reset-unusable">
			{strings.resetPassword.unusableTitle}
		</h1>
		<p>{strings.resetPassword.unusableBody}</p>
		<a
			class="flex min-h-touch items-center underline"
			href={resolve('/forgot-password')}
			data-testid="reset-request-new"
		>
			{strings.resetPassword.requestNewLink}
		</a>
	{/if}
</main>
