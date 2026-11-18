<script lang="ts">
	import { tick, untrack } from 'svelte';
	import VariableHelper from '#lib/components/VariableHelper.svelte';
	import type { FactContext } from '#lib/prompts/facts.ts';
	import { joinLabels, missingLabel, relationLabel } from '#lib/prompts/labels.ts';
	import {
		expand,
		isFanout,
		render,
		type FanoutPlan,
		type RenderResult
	} from '#lib/prompts/template.ts';
	import { strings } from '#lib/strings.ts';

	/**
	 * One input, two very different callers.
	 *
	 * The Journaler's "My questions" screen wires `onsubmit` to `sync/prompts.ts composePrompt`
	 * (offline-capable, mirror + outbox); the Steward's admin screen wires it to
	 * `api/adminPrompts.ts composeJournalPrompt` (online REST, because the sync push path is
	 * journaler-only). A third caller, the Viewer's Ask screen, reuses this box to reword an
	 * existing ask. The component knows about none of them — it collects words and hands them
	 * over, which is why the split does not leak into near-identical forms.
	 *
	 * `context` and `onfanout` are both optional and both default to null, so a caller that
	 * knows nothing about life facts gets exactly the plain box it had before: no helper, no
	 * preview, no fan-out routing.
	 *
	 * The preview runs the **local** engine (`#lib/prompts/template`), never the server's
	 * `/preview` endpoint. It is a pure function over ≤280 characters, so it is instant and it
	 * works with no signal — and a debounce would only make it feel laggy on the slow devices
	 * this app targets. `shared/template-cases.json` is what guarantees it agrees with the
	 * server about what the finished question will say.
	 */

	let {
		onsubmit,
		onfanout = null,
		context = null,
		voice = 'other',
		label = strings.prompts.composeLabel,
		placeholder = strings.prompts.composePlaceholder,
		submitLabel = strings.prompts.composeSubmit,
		testId = 'prompt-composer',
		initialText = '',
		primary = true
	}: {
		onsubmit: (text: string) => Promise<unknown> | unknown;
		/** When null, fan-out is unavailable and a fan-out template cannot be submitted. */
		onfanout?: ((text: string) => Promise<unknown>) | null;
		/** When null, there is no preview and no variable helper. */
		context?: FactContext | null;
		voice?: 'self' | 'other';
		label?: string;
		placeholder?: string;
		submitLabel?: string;
		testId?: string;
		/** Prefills the box, e.g. rewording an existing question. */
		initialText?: string;
		/** False when another composer on the screen already owns the one primary action (UX §7),
		 * e.g. the Ask screen's inline edit. */
		primary?: boolean;
	} = $props();

	// Matches `PromptComposeIn.text` on the server, so a question that types fine here cannot
	// be refused as too long after the fact.
	const MAX_LENGTH = 280;

	// `untrack` makes it explicit that this seeds the state once and is not a binding, which
	// keeps svelte-check at 0 warnings.
	let text = $state(untrack(() => initialText));
	let busy = $state(false);
	let failed = $state('');
	let textarea = $state<HTMLTextAreaElement | null>(null);

	// A fan-out expands against the collection as it stands on the server right now and writes
	// N rows in one transaction, so it has no offline queue verb by design (phase 6). Tracking
	// the connection lets the button say so *before* the tap rather than after a failed request.
	let online = $state(typeof navigator === 'undefined' ? true : navigator.onLine);

	$effect(() => {
		const update = (): void => {
			online = navigator.onLine;
		};
		update();
		window.addEventListener('online', update);
		window.addEventListener('offline', update);
		return () => {
			window.removeEventListener('online', update);
			window.removeEventListener('offline', update);
		};
	});

	type Preview =
		| { readonly kind: 'plain'; readonly result: RenderResult }
		| { readonly kind: 'fanout'; readonly plan: FanoutPlan; readonly plain: RenderResult };

	const trimmed = $derived(text.trim());

	const preview = $derived.by((): Preview | null => {
		if (context === null || trimmed === '') return null;
		if (!isFanout(trimmed)) return { kind: 'plain', result: render(trimmed, context) };
		// The plain render of a fan-out template is kept for the empty-collection case below:
		// with nobody to fan out over, the only remaining question is whether the text still
		// says something on its own.
		return { kind: 'fanout', plan: expand(trimmed, context), plain: render(trimmed, context) };
	});

	const fanoutAvailable = $derived(onfanout !== null && online);

	/** Why the button is refusing, in the writer's words — or '' when it is not refusing. */
	const blocked = $derived.by((): string => {
		if (preview === null || preview.kind !== 'fanout') return '';
		if (preview.plan.count > 0) return fanoutAvailable ? '' : strings.prompts.fanoutNeedsConnection;
		// Nobody to fan out over. The text may still stand on its own — it will not if the
		// `{each …}` was the subject of the sentence — so the plain render decides.
		if (preview.plan.resolved || preview.plain.resolved) return '';
		// `relation` is null only for the refused two-collection case, which needs its own line
		// rather than an empty-group one about a group nobody named.
		return preview.plan.relation === null
			? strings.prompts.fanoutMultiple
			: strings.prompts.fanoutEmpty(relationLabel(preview.plan.relation));
	});

	const canSubmit = $derived(trimmed.length > 0 && !busy && blocked === '');

	const buttonLabel = $derived(
		preview !== null && preview.kind === 'fanout' && preview.plan.count > 0
			? strings.prompts.fanoutSubmit(preview.plan.count)
			: submitLabel
	);

	/** Every unresolved token in a render, named the way an elder would name it. */
	function missingNote(missing: readonly string[]): string {
		return strings.prompts.previewMissing(joinLabels(missing.map(missingLabel)));
	}

	/**
	 * Splice a variable in at the caret, then put the caret back after it.
	 *
	 * `await tick()` first: `bind:value` rewrites the element's `value` when `text` changes, and
	 * setting the range before that lands would leave the caret at the end of the box.
	 */
	async function insert(token: string): Promise<void> {
		const element = textarea;
		const start = element?.selectionStart ?? text.length;
		const end = element?.selectionEnd ?? text.length;
		// The textarea's own `maxlength` cannot police a programmatic write. Refusing the insert
		// keeps the text submittable; the server would reject anything longer.
		if (text.length - (end - start) + token.length > MAX_LENGTH) return;

		text = text.slice(0, start) + token + text.slice(end);
		const caret = start + token.length;
		await tick();
		element?.focus();
		element?.setSelectionRange(caret, caret);
	}

	async function submit(event: SubmitEvent): Promise<void> {
		event.preventDefault();
		if (trimmed === '' || busy || blocked !== '') return;
		// Routed by what the words *are*, not by which screen is asking: a fan-out writes N rows
		// through a different endpoint, and queueing it as one question would be a lie.
		const fanoutHandler =
			preview !== null && preview.kind === 'fanout' && preview.plan.count > 0 ? onfanout : null;
		busy = true;
		failed = '';
		try {
			await (fanoutHandler === null ? onsubmit(trimmed) : fanoutHandler(trimmed));
			// Cleared only once the caller has accepted it. Blanking the field on a failure
			// would throw away the words that were just typed — the one thing this app must
			// never do (CLAUDE.md: a local unsynced draft must never be silently lost).
			text = '';
		} catch {
			failed = strings.prompts.composeFailed;
		} finally {
			busy = false;
		}
	}
</script>

<form class="flex flex-col gap-3" onsubmit={submit} data-testid={testId}>
	{#if context !== null}
		<VariableHelper onInsert={insert} {context} {voice} testId={`${testId}-variables`} />
	{/if}

	<label class="flex flex-col gap-2">
		<span class="text-lg">{label}</span>
		<textarea
			class="min-h-touch-lg rounded-xl border border-neutral-400 p-3 text-lg"
			rows="3"
			maxlength={MAX_LENGTH}
			bind:this={textarea}
			bind:value={text}
			{placeholder}
			data-testid={`${testId}-text`}></textarea>
	</label>

	{#if preview !== null}
		<!-- The finished question, never the template. Nobody should have to picture what
			 `{hometown}` will turn into (§13 truth-telling, §7 one clear outcome). -->
		<div class="rounded-xl border border-neutral-300 p-3" data-testid={`${testId}-preview`}>
			<p class="text-neutral-700">{strings.prompts.previewTitle}</p>

			{#if preview.kind === 'plain'}
				<p class="mt-1 text-lg" data-testid={`${testId}-preview-text`}>{preview.result.text}</p>
				{#if !preview.result.resolved}
					<p class="mt-1 text-neutral-600" data-testid={`${testId}-preview-missing`}>
						{missingNote(preview.result.missing)}
					</p>
				{/if}
			{:else if preview.plan.count > 0}
				<p class="mt-1 text-lg" data-testid={`${testId}-preview-count`}>
					{strings.prompts.fanoutCount(preview.plan.count)}
				</p>
				<ul class="mt-2 flex flex-col gap-2">
					{#each preview.plan.instances as instance (instance.factId)}
						<li class="text-lg" data-testid={`${testId}-preview-item`}>{instance.text}</li>
					{/each}
				</ul>
				{#if !preview.plan.resolved}
					<p class="mt-1 text-neutral-600" data-testid={`${testId}-preview-missing`}>
						{missingNote(preview.plan.missing)}
					</p>
				{/if}
			{:else}
				<p class="mt-1 text-neutral-600" data-testid={`${testId}-preview-empty`}>
					{strings.prompts.fanoutEmpty(relationLabel(preview.plan.relation ?? ''))}
				</p>
			{/if}
		</div>
	{/if}

	<button
		type="submit"
		class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
		disabled={!canSubmit}
		data-testid={`${testId}-submit`}
		data-primary={primary ? '' : undefined}
	>
		{busy ? strings.prompts.composeWorking : buttonLabel}
	</button>

	{#if blocked}
		<!-- Disabled is never enough on its own (§13): the reason sits next to the button, and
			 the typed words stay exactly where they are. -->
		<p role="status" data-testid={`${testId}-blocked`}>{blocked}</p>
	{/if}

	{#if failed}
		<!-- UX-PRINCIPLES §13: a quiet status line, never a dialog, and the text stays put. -->
		<p role="status" data-testid={`${testId}-error`}>{failed}</p>
	{/if}
</form>
