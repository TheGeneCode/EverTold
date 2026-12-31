<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { ApiError } from '#lib/api/client.ts';
	import { bootstrap } from '#lib/api/auth.ts';
	import { strings } from '#lib/strings.ts';
	import PasswordField from '#lib/components/PasswordField.svelte';
	import TextField from '#lib/components/TextField.svelte';
	import FieldError from '#lib/components/FieldError.svelte';
	import {
		blankError,
		newPasswordError,
		hasErrors,
		focusFirstInvalid,
		type FieldErrors
	} from '#lib/forms/validation.ts';

	let setupCode = $state('');
	let displayName = $state('');
	let password = $state('');
	let email = $state('');
	let working = $state(false);
	let error = $state('');
	let attempted = $state(false);

	const errors = $derived<FieldErrors<'code' | 'name' | 'password'>>(
		attempted
			? {
					code: blankError(setupCode, strings.formErrors.setupCodeMissing),
					name: blankError(displayName, strings.formErrors.nameMissing),
					password: newPasswordError(password)
				}
			: {}
	);

	async function submit(event: SubmitEvent) {
		// Captured before any await: `currentTarget` is null afterwards.
		const form = event.currentTarget as HTMLFormElement;
		event.preventDefault();
		attempted = true;
		if (hasErrors(errors)) {
			await focusFirstInvalid(form);
			return;
		}
		working = true;
		error = '';
		try {
			await bootstrap({
				setup_code: setupCode.trim(),
				display_name: displayName,
				password,
				email: email.trim() === '' ? undefined : email.trim()
			});
			await goto(resolve('/admin'), { replaceState: true });
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			working = false;
		}
	}
</script>

<svelte:head><title>{strings.titles.setup}</title></svelte:head>

<main class="mx-auto flex min-h-screen max-w-xl flex-col justify-center gap-6 p-6">
	<h1 class="text-2xl font-semibold">{strings.setup.title}</h1>
	<p>{strings.setup.intro}</p>

	<form class="flex flex-col gap-5" onsubmit={submit} novalidate>
		<!-- Hint shown always: the code is in the app's log, which nobody guesses unprompted. -->
		<TextField
			label={strings.setup.codeLabel}
			bind:value={setupCode}
			autocomplete="one-time-code"
			autocapitalize="characters"
			testid="setup-code"
			hint={strings.setup.codeHint}
			error={errors.code}
		/>

		<TextField
			label={strings.setup.nameLabel}
			bind:value={displayName}
			autocomplete="name"
			testid="setup-name"
			error={errors.name}
		/>

		<!-- Hint shown always, not only after a failure: help before the mistake, not after. -->
		<PasswordField
			label={strings.setup.passwordLabel}
			bind:value={password}
			autocomplete="new-password"
			testid="setup-password"
			hint={strings.setup.passwordHint}
			error={errors.password}
		/>

		<TextField
			label={strings.setup.emailLabel}
			bind:value={email}
			type="email"
			autocomplete="email"
			testid="setup-email"
			required={false}
		/>

		{#if error}
			<FieldError testid="auth-error" message={error} />
		{/if}

		<button
			class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
			type="submit"
			disabled={working}
			data-busy={working ? '' : undefined}
			data-testid="setup-submit"
		>
			{working ? strings.setup.working : strings.setup.submit}
		</button>
	</form>
</main>
