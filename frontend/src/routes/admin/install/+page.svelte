<script lang="ts">
	import { onMount } from 'svelte';
	import { strings } from '#lib/strings.ts';

	/** Chromium's deferred install prompt, if this browser offered one. */
	let deferred = $state<BeforeInstallPromptEvent | null>(null);
	let installed = $state(false);

	onMount(() => {
		// Chromium fires this instead of showing its own bar; iOS Safari never does, which
		// is exactly why the written walkthrough above is the primary path, not a fallback.
		const onPrompt = (event: BeforeInstallPromptEvent) => {
			event.preventDefault();
			deferred = event;
		};
		window.addEventListener('beforeinstallprompt', onPrompt);
		installed = window.matchMedia('(display-mode: standalone)').matches;
		return () => window.removeEventListener('beforeinstallprompt', onPrompt);
	});

	async function install() {
		const prompt = deferred;
		if (prompt === null) return;
		// One shot: the event cannot be re-prompted, so it is dropped either way.
		deferred = null;
		await prompt.prompt();
		const { outcome } = await prompt.userChoice;
		if (outcome === 'accepted') installed = true;
	}

	const platforms = [
		{ id: 'ios', heading: strings.install.iosHeading, steps: strings.install.iosSteps },
		{
			id: 'android',
			heading: strings.install.androidHeading,
			steps: strings.install.androidSteps
		},
		{ id: 'desktop', heading: strings.install.desktopHeading, steps: strings.install.desktopSteps }
	];
</script>

<svelte:head><title>{strings.titles.install}</title></svelte:head>

<main class="mx-auto flex max-w-3xl flex-col gap-8 p-6" data-testid="install-guide">
	<h1 class="text-2xl font-semibold">{strings.install.title}</h1>
	<p>{strings.install.intro}</p>

	<section class="flex flex-col gap-3">
		<h2 class="text-xl font-semibold">{strings.install.whyHeading}</h2>
		<p>{strings.install.whyBody}</p>
	</section>

	{#each platforms as platform (platform.id)}
		<section class="flex flex-col gap-3">
			<h2 class="text-xl font-semibold">{platform.heading}</h2>
			<ol
				class="flex list-decimal flex-col gap-3 pl-6"
				data-testid={`install-steps-${platform.id}`}
			>
				{#each platform.steps as step (step)}
					<li>{step}</li>
				{/each}
			</ol>
		</section>
	{/each}

	<section class="flex flex-col gap-3">
		<h2 class="text-xl font-semibold">{strings.install.checkHeading}</h2>
		<p>{strings.install.checkBody}</p>
	</section>

	<!-- Progressive enhancement: only Chromium ever offers this, and the steps above are what
		 an iPhone actually needs. Nothing here is a prerequisite for the walkthrough. -->
	{#if installed}
		<p data-testid="install-done">{strings.install.installed}</p>
	{:else if deferred !== null}
		<button
			class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white"
			onclick={install}
			data-testid="install-now"
		>
			{strings.install.installNow}
		</button>
	{/if}
</main>
