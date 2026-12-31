<script lang="ts">
	import { onMount, untrack } from 'svelte';
	import { online as browserOnline } from 'svelte/reactivity/window';
	import { beforeNavigate } from '$app/navigation';
	import { liveQuery } from 'dexie';
	import { attachmentsOfKind, type Attachment } from '#lib/api/attachments.ts';
	import type { Entry } from '#lib/api/entries.ts';
	import AudioAttachment from '#lib/components/AudioAttachment.svelte';
	import MemoryDatePicker from '#lib/components/MemoryDatePicker.svelte';
	import PendingUploads from '#lib/components/PendingUploads.svelte';
	import PhotoDateSuggestion from '#lib/components/PhotoDateSuggestion.svelte';
	import PhotoList from '#lib/components/PhotoList.svelte';
	import PhotoPicker from '#lib/components/PhotoPicker.svelte';
	import SaveBar from '#lib/components/SaveBar.svelte';
	import VoiceRecorder from '#lib/components/VoiceRecorder.svelte';
	import { features } from '#lib/features/store.svelte.ts';
	import { answerAudienceFor } from '#lib/journaler/answerAudience.ts';
	import { createAutosave, type AutosaveStatus } from '#lib/journaler/autosave.ts';
	import type { EntryFields, MemoryDate } from '#lib/journaler/fields.ts';
	import { nextAnnouncement, STALL_AFTER_MS } from '#lib/journaler/saveAnnouncement.ts';
	import { suggestMemoryDate } from '#lib/photos/dateSuggestion.ts';
	import { holdDuringPress } from '#lib/shell/pressHold.svelte.ts';
	import { engine } from '#lib/sync/engine.ts';
	import { createEntry, patchEntry } from '#lib/sync/entries.ts';
	import { db, type MirrorPrompt } from '#lib/sync/db.ts';
	import { appendToBody, audioAttachments } from '#lib/voice/transcript.ts';
	import { markAnswered } from '#lib/sync/prompts.ts';
	import { chipFor, type ChipState } from '#lib/sync/status.ts';
	import { strings } from '#lib/strings.ts';

	let {
		entry = null,
		journalId,
		answeredPromptId = null,
		answeredPrompt = null,
		journalerPersonId = null
	}: {
		entry?: Entry | null;
		journalId: string;
		/** Links the lazily-created entry to this prompt. Set once, at create, never patched. */
		answeredPromptId?: string | null;
		/** The mirrored question being answered, or null. Drives the composer's audience notice. */
		answeredPrompt?: MirrorPrompt | null;
		/** Who owns this journal — a question asked of themselves narrows nothing. */
		journalerPersonId?: string | null;
	} = $props();

	/** Rendered as read-only heading context above the title when a prompt is linked. */
	const promptText = $derived(answeredPrompt?.rendered_text ?? null);
	const audience = $derived(answerAudienceFor(answeredPrompt, journalerPersonId));

	// The editor takes ownership of the text the moment it mounts: from here on the autosave
	// engine is the only writer, so the prop is a starting point and never a live source.
	// `untrack` states that intent rather than leaving it to be inferred.
	const seed = untrack(() => entry);

	let entryId = $state<string | null>(seed?.id ?? null);
	let title = $state(seed?.title ?? '');
	let body = $state(seed?.body ?? '');
	let memoryDate = $state<MemoryDate>({
		occurred_precision: seed?.occurred_precision ?? 'unknown',
		occurred_start: seed?.occurred_start ?? null,
		occurred_end: seed?.occurred_end ?? null,
		era_label: seed?.era_label ?? null
	});
	let saveStatus = $state<AutosaveStatus>('idle');
	// The last entry the server confirmed. The save bar publishes *this* row, so it has to
	// survive the lazy create — before the first change there is nothing to publish.
	let current = $state<Entry | null>(seed);

	/** Serialises draft creation: two fast keystrokes must not create two entry rows. */
	let creating: Promise<string> | null = null;

	function fields(): EntryFields {
		return {
			// An untouched title is absent, not empty — the column is nullable and "" would render
			// as a blank heading rather than falling back to the body's first words.
			title: title.trim() === '' ? null : title,
			body,
			...memoryDate
		};
	}

	async function ensureEntryId(value: EntryFields): Promise<string> {
		if (entryId !== null) return entryId;
		if (creating === null) {
			// Created on the first change rather than on mount, so tapping Write and backing out
			// leaves no empty rows behind.
			creating = createEntry(
				journalId,
				{
					body: value.body,
					answered_prompt_id: answeredPromptId,
					// Absent, not null, when the answer is open: the key's absence is what tells the
					// server to run its own derivation (answer_audience.py) instead of overriding it.
					...(audience.visibility !== null ? { visibility: audience.visibility } : {})
				},
				audience.sharePersonId !== null ? { person_ids: [audience.sharePersonId] } : {}
			)
				.then((created) => {
					entryId = created.id;
					current = created;
					// Stop Home offering this question again immediately; the entry's own create op
					// is what carries the link to the server (sync/prompts.ts markAnswered docstring).
					// Best-effort: a mirror miss here must not undo the entry that was just created.
					if (answeredPromptId !== null) void markAnswered(answeredPromptId).catch(() => {});
					return created.id;
				})
				.finally(() => {
					creating = null;
				});
		}
		return creating;
	}

	const autosave = createAutosave<EntryFields>({
		// The outbox replaces the phase-4 localStorage draft belt entirely. `patchEntry`
		// writes the mirror and queues a durable op *before* any network call, so text that
		// never reaches the server is already safe on disk and reloads intact — the same
		// guarantee draftCache gave, now with a path back to the server.
		saveFn: async (value) => {
			const id = await ensureEntryId(value);
			current = await patchEntry(id, value);
		},
		onStatus: (next) => (saveStatus = next)
	});

	function change(): void {
		// The live region stays silent until this is true — see the `edited` declaration below.
		edited = true;
		autosave.change(fields());
	}

	// The Steward's voice switch, read once at mount; afterwards the live value is followed only
	// while the recorder is idle, so flipping it off never unmounts a recording in progress.
	let voiceOffered = $state(untrack(() => features.voiceRecording));
	let recorderBusy = $state(false);
	let pendingKey = $state(0);
	// Tracks both values, so when a busy recording ends it catches up with any flip that happened.
	$effect(() => {
		const live = features.voiceRecording;
		if (!recorderBusy) voiceOffered = live;
	});

	let photoBusy = $state(false);
	let dateSuggestion = $state<MemoryDate | null>(null);
	let datePickerKey = $state(0);

	function onUploadQueued(): void {
		pendingKey++;
		// Same as a keystroke for the save announcer; nothing is autosaved for a recording or photo.
		edited = true;
	}

	function onTakenDate(taken: string): void {
		dateSuggestion = suggestMemoryDate(taken, memoryDate, new Date());
	}

	function acceptDateSuggestion(): void {
		// The one on screen: a second photo can replace the live one between the press and the lift.
		const accepted = shown.current.dateSuggestion;
		if (!accepted) return;
		onMemoryDateChange(accepted);
		dateSuggestion = null;
		datePickerKey++;
	}

	// Uploaded recordings come from the live mirror row, so words that arrive while the editor is
	// open show up without a reload.
	let recordings = $state<Attachment[]>([]);
	let photos = $state<Attachment[]>([]);
	$effect(() => {
		const id = entryId;
		if (id === null) {
			recordings = [];
			photos = [];
			return;
		}
		const subscription = liveQuery(() => db.entries.get(id)).subscribe({
			next: (row) => {
				recordings = row ? audioAttachments(row) : [];
				photos = row ? attachmentsOfKind(row, 'photo') : [];
			},
			error: (caught) => console.error('recordings query failed', caught)
		});
		return () => subscription.unsubscribe();
	});

	// Fix/Try again/Remove are direct REST calls, so they say so before the tap when offline.
	const online = $derived(browserOnline.current ?? true);

	// Everything above the Save bar that can change height with no tap asking for it.
	const shown = holdDuringPress(() => ({
		online,
		photos,
		recordings,
		voiceOffered,
		dateSuggestion
	}));

	/** An ordinary edit: `change()` is the autosave path, so this is conflict-safe by construction. */
	function insertWords(words: string): void {
		body = appendToBody(body, words);
		change();
	}

	function onMemoryDateChange(value: MemoryDate): void {
		memoryDate = value;
		// A date set by hand makes any showing suggestion stale.
		dateSuggestion = null;
		change();
	}

	onMount(() => {
		// visibilitychange is the only reliable signal on iOS when someone switches apps: neither
		// unload nor pagehide fires dependably there. Never `beforeunload` with a prompt —
		// UX-PRINCIPLES §11 forbids the unsaved-changes dialog outright.
		const onHide = () => {
			if (document.visibilityState === 'hidden') void autosave.flush();
		};
		document.addEventListener('visibilitychange', onHide);
		return () => {
			document.removeEventListener('visibilitychange', onHide);
			autosave.dispose();
		};
	});

	// Fire-and-forget: flush cannot delay the navigation, but the local mirror was written before
	// the request went out, so a save that loses the race is still recoverable on the next load.
	beforeNavigate(() => {
		void autosave.flush();
	});

	/**
	 * What the chip says. Not derived from `saveStatus` alone: "saved" now only means the
	 * outbox has the text, and whether it has *reached the family* is a question only the
	 * outbox can answer — so the state is fetched rather than computed.
	 */
	let chip = $state<ChipState>('hidden');
	/**
	 * Latest-wins: a settled check awaits IndexedDB twice while a typing check resolves at once,
	 * so a check started just before a keystroke can land after it and overwrite "Saving…" with a
	 * stale verdict. Plain `let`, not `$state` — the effects below must not track it.
	 */
	let chipRequest = 0;
	function refreshChip(id: string | null, typing: boolean): void {
		const request = ++chipRequest;
		void chipFor(id, typing).then((next) => {
			if (request === chipRequest) chip = next;
		});
	}
	$effect(() => {
		refreshChip(entryId, saveStatus === 'pending');
	});

	// A background sync landing is the other thing that can change the answer, and it happens
	// with no keystroke to trigger the effect above.
	$effect(() =>
		engine.subscribe(() => {
			// Mid-keystroke the debounce owns the chip; a sync settling some *other* entry must
			// not overwrite "Saving…" with a stale verdict.
			if (saveStatus === 'pending') return;
			refreshChip(entryId, false);
		})
	);

	/**
	 * What a screen reader hears. Deliberately not `statusText`: the chip flips pending → shared on
	 * every keystroke pause and a polite live region speaks every flip, which is one announcement
	 * per typing gap for a whole dictation session (UX-AUDIT Findings #6). This region carries
	 * settled outcomes only, so re-settling writes back the same string and says nothing.
	 */
	// Not a writable `$derived`, despite the shape: this is a reducer over its own previous value
	// (the effect below feeds `announcement` back in through `untrack`), which `$derived` cannot
	// express — a `$derived` reading itself is a cycle. The lint rule only sees $state + $effect.
	// eslint-disable-next-line svelte/prefer-writable-derived
	let announcement = $state('');
	/** Set by the first change of this session. Opening an old story announces nothing. */
	let edited = $state(false);
	/** Set when a save has been unsettled long enough that silence would be the wrong answer. */
	let stalled = $state(false);

	// Anchored to the *edge* into `pending`: Svelte skips this effect when `chip` is reassigned its
	// current value, so typing on through a pending save does not restart the clock. Any settle
	// re-runs it down the `!== 'pending'` branch and clears the flag.
	$effect(() => {
		if (chip !== 'pending') {
			stalled = false;
			return;
		}
		const timer = setTimeout(() => (stalled = true), STALL_AFTER_MS);
		return () => clearTimeout(timer);
	});

	// Reads `announcement` untracked and writes it: tracking its own output here would be a loop.
	// `chip`, `edited`, and `stalled` are the tracked inputs.
	$effect(() => {
		announcement = nextAnnouncement(
			untrack(() => announcement),
			{ chip, edited, stalled }
		);
	});

	const statusText = $derived(
		{
			hidden: strings.editor.savingIdle,
			pending: strings.editor.savingPending,
			local: strings.editor.savedLocally,
			shared: strings.editor.savedShared
		}[chip]
	);
</script>

<div data-testid="entry-editor">
	<!-- Two regions, one status. The chip stays a chip (a failed save is a status, never a dialog —
		 UX-PRINCIPLES §13) but is hidden from assistive tech, because its pending → shared churn is
		 what made the old single live region speak on every keystroke pause. The sr-only region
		 below carries the same truth at a cadence somebody can write through. -->
	<!-- The invisible copy of the longest wording shares the chip's grid cell, so the chip keeps one
		 height whatever it says and at any text size. On a phone that wording wraps to two lines and
		 "Safe ✓" is one: without this, a sync landing mid-tap pulled everything below up a line, and
		 the tap on "Keep this private" landed beside the button and was lost. -->
	<div class="grid text-neutral-600">
		<p class="invisible col-start-1 row-start-1">{strings.editor.savedLocally}</p>
		<p class="col-start-1 row-start-1" aria-hidden="true" data-testid="save-status">{statusText}</p>
	</div>
	<p class="sr-only" role="status" aria-live="polite" data-testid="save-announcement">
		{announcement}
	</p>

	{#if promptText !== null}
		<!-- Read-only: the question is context, not an editable field, and it makes this entry
			 visibly "an answer to this question" for as long as the writer is on this screen. -->
		<p class="mt-2 text-xl leading-relaxed font-semibold" data-testid="prompt-context">
			{strings.prompts.answeringHeading}
			{promptText}
		</p>
	{/if}

	<label class="mt-2 flex flex-col gap-1">
		<span>{strings.editor.titleLabel}</span>
		<input
			type="text"
			class="min-h-touch w-full rounded-xl border border-neutral-400 px-3 text-lg"
			placeholder={strings.editor.titlePlaceholder}
			bind:value={title}
			oninput={change}
			onblur={() => void autosave.flush()}
			data-testid="entry-title"
		/>
	</label>

	<label class="mt-4 flex flex-col gap-1">
		<span>{strings.editor.bodyLabel}</span>
		<!-- The 1.125rem floor is not decoration: below 16px iOS Safari zooms the viewport on
			 focus and the writer loses their place mid-sentence. No formatting toolbar — v1
			 entries are plain paragraphs. -->
		<textarea
			class="min-h-[50vh] w-full rounded-xl border border-neutral-400 p-3 text-lg leading-relaxed"
			style="font-size: 1.125rem"
			placeholder={strings.editor.bodyPlaceholder}
			autocapitalize="sentences"
			spellcheck="true"
			autocorrect="on"
			bind:value={body}
			oninput={change}
			onblur={() => void autosave.flush()}
			data-testid="entry-body"></textarea>
	</label>

	<div class="mt-4">
		<PhotoPicker
			bind:busy={photoBusy}
			ensureEntry={() => ensureEntryId(fields())}
			onqueued={onUploadQueued}
			ontakendate={onTakenDate}
		/>
	</div>
	<PhotoList
		photos={shown.current.photos}
		actions={{ online: shown.current.online, onchanged: () => void engine.syncNow() }}
	/>
	<!-- `recorderBusy`: the switch can flip off under the very tap that starts a recording. -->
	{#if shown.current.voiceOffered || recorderBusy}
		<div class="mt-4">
			<VoiceRecorder
				bind:busy={recorderBusy}
				ensureEntry={() => ensureEntryId(fields())}
				onqueued={onUploadQueued}
			/>
		</div>
	{/if}
	{#if shown.current.recordings.length > 0}
		<section aria-label={strings.voice.recordingsLabel} class="mt-4 flex flex-col gap-4">
			{#each shown.current.recordings as recording (recording.id)}
				<AudioAttachment
					attachment={recording}
					actions={{
						online: shown.current.online,
						bodyText: body,
						oninsert: insertWords,
						onchanged: () => void engine.syncNow()
					}}
				/>
			{/each}
		</section>
	{/if}
	<!-- Always rendered when rows exist, whatever the Steward's switch says: a recording already on
		 this phone stays visible and keeps uploading. -->
	<PendingUploads {entryId} refreshKey={pendingKey} />

	{#if shown.current.dateSuggestion}
		<PhotoDateSuggestion
			suggestion={shown.current.dateSuggestion}
			onaccept={acceptDateSuggestion}
			ondismiss={() => (dateSuggestion = null)}
		/>
	{/if}
	<!-- The picker snapshots its props once (`untrack`, MemoryDatePicker.svelte), so an accepted
		 suggestion only shows if it re-mounts. -->
	{#key datePickerKey}
		<MemoryDatePicker
			precision={memoryDate.occurred_precision}
			start={memoryDate.occurred_start}
			end={memoryDate.occurred_end}
			eraLabel={memoryDate.era_label}
			birthYear={null}
			onchange={onMemoryDateChange}
		/>
	{/key}

	<div data-testid="entry-save-bar-slot">
		<SaveBar
			entry={current}
			{journalId}
			onsaved={(updated) => (current = updated)}
			flush={() => autosave.flush()}
			notice={audience.notice}
		/>
	</div>
</div>
