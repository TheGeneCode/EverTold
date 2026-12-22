<script lang="ts">
	import { resolve } from '$app/paths';
	import { otherTellings, type Telling } from '#lib/tellings.ts';
	import { strings } from '#lib/strings.ts';
	import { db, type MirrorEntry } from '#lib/sync/db.ts';
	import { engine } from '#lib/sync/engine.ts';
	import { cachedJournals } from '#lib/sync/journals.ts';
	import { entriesInTellingGroup } from '#lib/sync/mirror.ts';
	import { readAuth } from '#lib/sync/session.ts';

	/**
	 * The other tellings of a shared question, as links.
	 *
	 * Findings come only from the mirror, so visibility is inherited from the pull and never
	 * re-decided here: a telling made private or trashed disappears after the next pull exactly
	 * like the entry itself. Renders nothing when there is nothing to show. The anchoring rule
	 * (a Journaler sees these only after publishing) lives with the caller.
	 */
	let { entry }: { entry: MirrorEntry } = $props();

	let tellings = $state<Telling[]>([]);

	// Loads can overlap (mount, entry change, engine tick) and settle out of order; only the
	// newest may write — same reasoning as `ask/+page.svelte::refreshAsked`.
	let refreshToken = 0;

	async function refresh(): Promise<void> {
		const token = ++refreshToken;
		const group = entry.telling_group_id;
		let next: Telling[] = [];
		if (group !== null && group !== undefined) {
			try {
				const [auth, journals, rows] = await Promise.all([
					readAuth(db),
					cachedJournals(),
					entriesInTellingGroup(db, group)
				]);
				if (auth !== null) next = otherTellings(entry, rows, journals, auth.person_id);
			} catch {
				// A missing link is not an error worth telling an elder about.
				next = [];
			}
		}
		if (token === refreshToken) tellings = next;
	}

	$effect(() => {
		void entry.id;
		void refresh();
	});

	$effect(() => engine.subscribe(() => void refresh()));
</script>

{#if tellings.length > 0}
	<section class="no-print mt-8" data-testid="other-tellings">
		<h2 class="text-xl font-semibold">{strings.tellings.otherTellingsHeading}</h2>
		<ul class="mt-3 flex flex-col gap-3">
			{#each tellings as telling (telling.entryId)}
				<li>
					<a
						class="flex min-h-touch flex-col justify-center rounded-2xl border border-neutral-300 p-4"
						href={telling.own
							? resolve('/(journaler)/entries/[id]', { id: telling.entryId })
							: resolve('/(viewer)/read/[id]', { id: telling.entryId })}
						data-testid="other-telling-link"
					>
						<span class="underline">
							{strings.tellings.otherTellingLink(telling.journalerName)}
						</span>
						<span class="text-neutral-600">{telling.heading}</span>
					</a>
				</li>
			{/each}
		</ul>
	</section>
{/if}
