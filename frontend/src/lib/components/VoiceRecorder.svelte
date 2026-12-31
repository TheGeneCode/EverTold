<script lang="ts">
	import { onMount } from 'svelte';
	import { beforeNavigate } from '$app/navigation';
	import { db, type PendingUpload } from '#lib/sync/db.ts';
	import { engine } from '#lib/sync/engine.ts';
	import { extensionFor, queueRecording } from '#lib/sync/uploads.ts';
	import { strings } from '#lib/strings.ts';
	import { formatClock } from '#lib/voice/clock.ts';
	import {
		classifyError,
		MAX_RECORDING_MS,
		recordingSupported,
		startRecording,
		type ActiveRecording,
		type FinishedRecording,
		type RecorderDeps,
		type RecorderError
	} from '#lib/voice/recorder.ts';

	/**
	 * One big "Record your answer" control. The invariant this component exists to keep: a
	 * recording is never lost. The audio goes to IndexedDB (`queueRecording`) *before* anything
	 * touches the network, a failure keeps the audio in component state with a retry and a
	 * download, and leaving the screen mid-recording still stops and queues it.
	 *
	 * Deliberately does not read the `features` store: whether voice is offered at all is the
	 * editor's decision (it must not unmount a recording in progress when the switch flips).
	 */
	let {
		ensureEntry,
		onqueued,
		deps,
		busy = $bindable(false)
	}: {
		/** True while recording or holding unsaved audio — the host must not unmount then. */
		busy?: boolean;
		/** The editor's lazy create: resolves the entry id, creating the entry if need be. */
		ensureEntry: () => Promise<string>;
		onqueued?: (row: PendingUpload) => void;
		/** Test seam for the browser recorder APIs; production passes nothing. */
		deps?: RecorderDeps;
	} = $props();

	/** "Two minutes left" — the copy names the number, so the threshold follows it. */
	const NEAR_LIMIT_MS = MAX_RECORDING_MS - 2 * 60 * 1000;

	type Phase = 'idle' | 'starting' | 'recording' | 'saving';

	const supported = $derived(recordingSupported(deps));

	let phase = $state<Phase>('idle');
	let error = $state<RecorderError | null>(null);
	/** Audio that could not be queued. Held here, with a retry and a download, until it is. */
	let unsaved = $state<FinishedRecording | null>(null);
	let elapsedMs = $state(0);
	/** Screen-reader status: only "Recording" at the start and the saved message at the end. */
	let announcement = $state('');

	// Not reactive on purpose: the template keys off `phase`, and the stop / auto-stop / leave
	// paths each claim the recording by nulling this synchronously, so exactly one of them
	// queues it even when the 20-minute cap and a tap on Stop land together.
	let active: ActiveRecording | null = null;
	let left = false;

	$effect(() => {
		busy = phase !== 'idle' || unsaved !== null;
	});

	const errorCopy: Record<RecorderError, string> = {
		denied: strings.voice.denied,
		'no-device': strings.voice.noMic,
		failed: strings.voice.failed,
		unsupported: strings.voice.unsupported
	};

	/**
	 * Queue first, then sync. Never rejects: a failure keeps `r` in `unsaved` and logs, which is
	 * what lets the leave paths call this fire-and-forget.
	 */
	async function persist(r: FinishedRecording): Promise<void> {
		phase = 'saving';
		let row: PendingUpload;
		try {
			const entryId = await ensureEntry();
			row = await queueRecording(db, {
				entryId,
				blob: r.blob,
				mime: r.mime,
				durationMs: r.durationMs
			});
		} catch (err) {
			unsaved = r;
			phase = 'idle';
			console.error('A recording could not be saved on this device.', err);
			return;
		}
		// From here the row is durable. Nothing below may put `r` back into `unsaved`, or a
		// "Try again" would queue the same recording twice.
		unsaved = null;
		phase = 'idle';
		announcement = strings.voice.savedOnDevice;
		try {
			onqueued?.(row);
		} catch (err) {
			console.error('onqueued failed after a recording was queued.', err);
		}
		void engine.syncNow().catch(() => {
			// The engine retries on its own triggers (online, focus); the row is already safe.
		});
	}

	async function start(): Promise<void> {
		if (phase !== 'idle' || unsaved !== null) return;
		error = null;
		announcement = '';
		phase = 'starting';
		let rec: ActiveRecording;
		try {
			rec = await startRecording(deps);
		} catch (err) {
			error = classifyError(err);
			phase = 'idle';
			return;
		}
		if (left) {
			// The permission prompt outlived the screen. Whatever the mic caught still gets queued.
			void rec.cancelOnUnmount().then((r) => (r === null ? undefined : persist(r)));
			return;
		}
		active = rec;
		elapsedMs = 0;
		phase = 'recording';
		announcement = strings.voice.recording;
		rec.onAutoStop((r) => {
			if (active !== rec) return;
			active = null;
			void persist(r);
		});
	}

	async function stop(): Promise<void> {
		const rec = active;
		if (rec === null) return;
		active = null;
		phase = 'saving';
		let r: FinishedRecording;
		try {
			r = await rec.stop();
		} catch {
			phase = 'idle';
			error = 'failed';
			return;
		}
		if (r.blob.size === 0) {
			// Nothing was caught; `queueRecording` refuses an empty blob, and offering "Try
			// again" on it would loop forever. Say so and let them record again.
			phase = 'idle';
			error = 'failed';
			return;
		}
		await persist(r);
	}

	function tryAgain(): void {
		if (unsaved === null || phase !== 'idle') return;
		void persist(unsaved);
	}

	/**
	 * Leaving the screen (tab tap, back, unmount) never discards audio: an active recording is
	 * stopped and queued, and audio from an earlier failed save gets one more attempt.
	 */
	function rescue(): void {
		const rec = active;
		if (rec !== null) {
			active = null;
			void rec.cancelOnUnmount().then((r) => (r === null ? undefined : persist(r)));
			return;
		}
		if (unsaved !== null && phase !== 'saving') void persist(unsaved);
	}

	beforeNavigate(() => {
		rescue();
	});

	onMount(() => () => {
		left = true;
		rescue();
	});

	$effect(() => {
		if (phase !== 'recording') return;
		const timer = setInterval(() => {
			if (active !== null) elapsedMs = active.elapsedMs();
		}, 1000);
		return () => clearInterval(timer);
	});

	const copyUrl = $derived(unsaved === null ? null : URL.createObjectURL(unsaved.blob));
	$effect(() => {
		const url = copyUrl;
		return () => {
			if (url !== null) URL.revokeObjectURL(url);
		};
	});
	const copyName = $derived(unsaved === null ? '' : `recording.${extensionFor(unsaved.mime)}`);
</script>

<div class="mt-4" data-testid="voice-recorder">
	<p class="sr-only" role="status" aria-live="polite" data-testid="voice-announcement">
		{announcement}
	</p>

	{#if !supported}
		<!-- Never a dead button: no Record control at all, and one quiet line saying why. -->
		<p class="text-lg text-neutral-600" data-testid="voice-unsupported">
			{strings.voice.unsupported}
		</p>
	{:else if unsaved !== null}
		<p
			class="text-lg leading-relaxed text-neutral-800"
			role="status"
			data-testid="voice-save-failed"
		>
			{strings.voice.saveFailed}
		</p>
		<button
			type="button"
			class="mt-2 min-h-touch w-full rounded-xl border border-neutral-400 px-4 text-lg"
			onclick={tryAgain}
			disabled={phase === 'saving'}
			data-busy={phase === 'saving' ? '' : undefined}
			data-testid="voice-try-again"
		>
			{phase === 'saving' ? strings.busy.saving : strings.voice.tryAgain}
		</button>
		{#if copyUrl !== null}
			<!-- A `blob:` object URL for a download, not a route: `resolve()` does not apply.
				 Element-wide because `href` is not the first attribute. -->
			<!-- eslint-disable svelte/no-navigation-without-resolve -->
			<a
				class="mt-2 flex min-h-touch w-full items-center justify-center rounded-xl border border-neutral-400 px-4 text-lg"
				href={copyUrl}
				download={copyName}
				data-testid="voice-save-copy"
			>
				{strings.voice.saveCopy}
			</a>
			<!-- eslint-enable svelte/no-navigation-without-resolve -->
		{/if}
	{:else if phase === 'recording'}
		<div class="flex items-center justify-center gap-3 text-lg" aria-hidden="true">
			<span class="inline-block h-3 w-3 rounded-full bg-red-600"></span>
			<span>{strings.voice.recording}</span>
			<span class="font-semibold tabular-nums" data-testid="voice-elapsed">
				{formatClock(elapsedMs)}
			</span>
		</div>
		{#if elapsedMs >= NEAR_LIMIT_MS}
			<p class="mt-2 text-lg text-neutral-800" data-testid="voice-near-limit">
				{strings.voice.nearLimit}
			</p>
		{/if}
		<button
			type="button"
			class="mt-2 flex min-h-touch w-full items-center justify-center gap-2 rounded-xl border-2 border-neutral-900 bg-neutral-900 px-4 text-lg text-white"
			onclick={() => void stop()}
			data-testid="voice-stop"
		>
			<svg width="24" height="24" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
				<rect x="6" y="6" width="12" height="12" rx="2" />
			</svg>
			<span>{strings.voice.stop}</span>
		</button>
	{:else}
		<!-- Recording works offline: there is deliberately no online check anywhere here. -->
		<button
			type="button"
			class="flex min-h-touch w-full items-center justify-center gap-2 rounded-xl border border-neutral-400 px-4 text-lg"
			onclick={() => void start()}
			disabled={phase !== 'idle'}
			data-busy={phase !== 'idle' ? '' : undefined}
			data-testid="voice-record"
		>
			<svg
				width="24"
				height="24"
				viewBox="0 0 24 24"
				fill="none"
				stroke="currentColor"
				stroke-width="2"
				stroke-linecap="round"
				stroke-linejoin="round"
				aria-hidden="true"
			>
				<rect x="9" y="3" width="6" height="11" rx="3" />
				<path d="M5 11a7 7 0 0 0 14 0" />
				<path d="M12 18v3" />
			</svg>
			<span>
				{phase === 'starting'
					? strings.busy.gettingReady
					: phase === 'saving'
						? strings.busy.saving
						: strings.voice.record}
			</span>
		</button>
		{#if error !== null}
			<p
				class="mt-2 text-lg leading-relaxed text-neutral-800"
				role="status"
				data-testid="voice-error"
			>
				{errorCopy[error]}
			</p>
		{/if}
	{/if}
</div>
