<script lang="ts">
	import { strings } from '#lib/strings.ts';
	import FieldError from '#lib/components/FieldError.svelte';

	let {
		label,
		value = $bindable(''),
		autocomplete,
		testid,
		hint,
		error
	}: {
		label: string;
		value?: string;
		autocomplete: 'current-password' | 'new-password';
		testid: string;
		hint?: string;
		error?: string;
	} = $props();

	let revealed = $state(false);
</script>

<label class="flex flex-col gap-2">
	<span>{label}</span>
	<div class="flex flex-wrap items-stretch gap-2">
		<input
			class="min-h-touch min-w-0 flex-1 rounded-xl border border-neutral-400 px-4 text-lg aria-[invalid=true]:border-2 aria-[invalid=true]:border-red-800"
			type={revealed ? 'text' : 'password'}
			{autocomplete}
			bind:value
			data-testid={testid}
			required
			aria-invalid={error ? 'true' : undefined}
			aria-describedby={error ? `${testid}-error` : undefined}
		/>
		<button
			class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg aria-pressed:border-neutral-800 aria-pressed:bg-neutral-800 aria-pressed:text-white"
			type="button"
			aria-pressed={revealed}
			onclick={() => (revealed = !revealed)}
			data-testid={`${testid}-toggle`}
		>
			{revealed ? strings.passwordField.hide : strings.passwordField.show}
		</button>
	</div>
	{#if hint}
		<span class="text-neutral-700">{hint}</span>
	{/if}
	{#if error}
		<FieldError id={`${testid}-error`} testid={`${testid}-error`} message={error} />
	{/if}
</label>
