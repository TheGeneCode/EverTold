<script lang="ts">
	import { onMount } from 'svelte';
	import { resolve } from '$app/paths';
	import { fetchHelpContact, type HelpContact } from '#lib/api/auth.ts';
	import { strings } from '#lib/strings.ts';

	// Where a signed-out arrival lands when a deep link's session is gone
	// (`#lib/session.ts::decideBootRoute`). No session exists here, so this reuses the same
	// unauthenticated help-contact endpoint the shells already call — never a second one.
	let help = $state<HelpContact | null>(null);

	onMount(() => {
		fetchHelpContact()
			.then((contact) => (help = contact))
			.catch(() => {
				// No help contact is still a page that explains itself and offers the Steward
				// sign-in link below — never a dead end (UX-PRINCIPLES §14).
			});
	});
</script>

<svelte:head><title>{strings.titles.needsLink}</title></svelte:head>

<main
	class="mx-auto flex min-h-screen max-w-xl flex-col justify-center gap-6 p-6"
	data-testid="needs-link"
>
	<h1 class="text-2xl font-semibold">{strings.needsLink.title}</h1>
	<p class="text-lg text-neutral-700">{strings.needsLink.body}</p>

	{#if help}
		{#if help.phone}
			<a class="flex min-h-touch items-center underline" href={`tel:${help.phone}`}>
				{strings.needsLink.action(help.steward_name)}
			</a>
		{:else}
			<p class="flex min-h-touch items-center">{strings.needsLink.action(help.steward_name)}</p>
		{/if}
	{/if}

	<a class="mt-6 flex min-h-touch items-center underline" href={resolve('/login')}>
		{strings.needsLink.stewardSignIn}
	</a>
</main>
