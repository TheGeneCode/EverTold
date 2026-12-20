<script lang="ts">
	import type { HTMLInputAttributes } from 'svelte/elements';
	import FieldError from '#lib/components/FieldError.svelte';

	let {
		label,
		value = $bindable(''),
		type = 'text',
		autocomplete,
		autocapitalize,
		testid,
		hint,
		required = true,
		error
	}: {
		label: string;
		value?: string;
		type?: 'text' | 'email';
		autocomplete: HTMLInputAttributes['autocomplete'];
		autocapitalize?: 'characters' | 'off';
		testid: string;
		hint?: string;
		required?: boolean;
		error?: string;
	} = $props();
</script>

<label class="flex flex-col gap-2">
	<span>{label}</span>
	<input
		class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg aria-[invalid=true]:border-2 aria-[invalid=true]:border-red-800"
		{type}
		{autocomplete}
		{autocapitalize}
		bind:value
		data-testid={testid}
		{required}
		aria-invalid={error ? 'true' : undefined}
		aria-describedby={error ? `${testid}-error` : undefined}
	/>
	{#if hint}
		<span class="text-base">{hint}</span>
	{/if}
	{#if error}
		<FieldError id={`${testid}-error`} testid={`${testid}-error`} message={error} />
	{/if}
</label>
