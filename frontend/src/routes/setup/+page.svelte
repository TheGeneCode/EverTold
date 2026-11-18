<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { ApiError } from '#lib/api/client.ts';
	import { bootstrap } from '#lib/api/auth.ts';
	import { strings } from '#lib/strings.ts';
	import PasswordField from '#lib/components/PasswordField.svelte';

	const MIN_PASSWORD_LENGTH = 12;

	let setupCode = $state('');
	let displayName = $state('');
	let password = $state('');
	let email = $state('');
	let working = $state(false);
	let error = $state('');

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (password.length < MIN_PASSWORD_LENGTH) {
			error = strings.setup.passwordHint;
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

	<form class="flex flex-col gap-5" onsubmit={submit}>
		<!-- Hint shown always: the code is in the app's log, which nobody guesses unprompted. -->
		<label class="flex flex-col gap-2">
			<span>{strings.setup.codeLabel}</span>
			<input
				class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
				type="text"
				autocomplete="one-time-code"
				autocapitalize="characters"
				bind:value={setupCode}
				data-testid="setup-code"
				required
			/>
			<span class="text-base">{strings.setup.codeHint}</span>
		</label>

		<label class="flex flex-col gap-2">
			<span>{strings.setup.nameLabel}</span>
			<input
				class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
				type="text"
				autocomplete="name"
				bind:value={displayName}
				data-testid="setup-name"
				required
			/>
		</label>

		<!-- Hint shown always, not only after a failure: help before the mistake, not after. -->
		<PasswordField
			label={strings.setup.passwordLabel}
			bind:value={password}
			autocomplete="new-password"
			testid="setup-password"
			hint={strings.setup.passwordHint}
		/>

		<label class="flex flex-col gap-2">
			<span>{strings.setup.emailLabel}</span>
			<input
				class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
				type="email"
				autocomplete="email"
				bind:value={email}
				data-testid="setup-email"
			/>
		</label>

		{#if error}
			<p data-testid="auth-error">{error}</p>
		{/if}

		<button
			class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
			type="submit"
			disabled={working}
			data-testid="setup-submit"
		>
			{working ? strings.setup.working : strings.setup.submit}
		</button>
	</form>
</main>
