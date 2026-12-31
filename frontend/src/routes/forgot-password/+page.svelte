<script lang="ts">
	import { resolve } from '$app/paths';
	import { forgotPassword } from '#lib/api/auth.ts';
	import { strings } from '#lib/strings.ts';
	import TextField from '#lib/components/TextField.svelte';
	import {
		blankError,
		focusFirstInvalid,
		hasErrors,
		type FieldErrors
	} from '#lib/forms/validation.ts';

	let displayName = $state('');
	let working = $state(false);
	let submitted = $state(false);
	let attempted = $state(false);

	const errors = $derived<FieldErrors<'name'>>(
		attempted ? { name: blankError(displayName, strings.formErrors.nameMissing) } : {}
	);

	async function submit(event: SubmitEvent) {
		// Captured before any await: `currentTarget` is null afterwards.
		const form = event.currentTarget as HTMLFormElement;
		event.preventDefault();
		attempted = true;
		// A blank name is the one thing this form can say without enumerating accounts: it
		// never reaches the server, so it reveals nothing about who exists.
		if (hasErrors(errors)) {
			await focusFirstInvalid(form);
			return;
		}
		working = true;
		try {
			await forgotPassword(displayName);
		} catch {
			// Same non-enumeration guarantee holds on failure too: a network error and a
			// rejected request both still show the one confirmation screen. There is nothing
			// this form can safely tell the caller apart from "we tried."
		} finally {
			working = false;
			submitted = true;
		}
	}
</script>

<svelte:head><title>{strings.titles.forgotPassword}</title></svelte:head>

<main class="mx-auto flex min-h-screen max-w-xl flex-col justify-center gap-6 p-6">
	{#if !submitted}
		<h1 class="text-2xl font-semibold">{strings.forgotPassword.title}</h1>
		<p>{strings.forgotPassword.intro}</p>

		<form class="flex flex-col gap-5" onsubmit={submit} novalidate>
			<TextField
				label={strings.forgotPassword.nameLabel}
				bind:value={displayName}
				autocomplete="username"
				testid="forgot-name"
				error={errors.name}
			/>

			<button
				class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
				type="submit"
				disabled={working}
				data-busy={working ? '' : undefined}
				data-testid="forgot-submit"
			>
				{working ? strings.forgotPassword.working : strings.forgotPassword.submit}
			</button>
		</form>
	{:else}
		<h1 class="text-2xl font-semibold" data-testid="forgot-confirmation">
			{strings.forgotPassword.confirmationTitle}
		</h1>
		<p>{strings.forgotPassword.confirmationBody}</p>
	{/if}

	<section class="text-neutral-700">
		<p>{strings.forgotPassword.noEmailTitle}</p>
		<p>{strings.forgotPassword.noEmailBody}</p>
	</section>

	<a
		class="flex min-h-touch items-center justify-center underline"
		href={resolve('/login')}
		data-testid="forgot-back-to-login"
	>
		{strings.forgotPassword.backToLogin}
	</a>
</main>
