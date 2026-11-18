<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { ApiError } from '#lib/api/client.ts';
	import {
		createJournaler,
		createViewer,
		listAudiences,
		listPeople,
		type AdminPerson
	} from '#lib/api/admin.ts';
	import { holdIssued } from '#lib/admin/issued.svelte.ts';
	import {
		personLinkSummary,
		personSummary,
		sortPeople,
		writtenJournalId,
		formatDate
	} from '#lib/admin/people.ts';
	import { livePeople, removedPeople } from '#lib/admin/removal.ts';
	import { strings } from '#lib/strings.ts';

	let people = $state<AdminPerson[] | null>(null);
	let error = $state('');
	let working = $state(false);

	let journalerName = $state('');
	let viewerName = $state('');
	let viewerJournalId = $state('');

	const live = $derived(livePeople(people ?? []));
	const removed = $derived(removedPeople(people ?? []));

	const journalers = $derived(
		livePeople(people ?? [])
			.map((person) => ({ person, journal_id: writtenJournalId(person) }))
			.filter((row) => row.journal_id !== null)
	);

	$effect(() => {
		void refresh();
	});

	async function refresh() {
		try {
			// One fetch including removed people, split below: two requests could disagree and
			// show somebody in both halves.
			people = sortPeople(await listPeople(true));
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		}
	}

	/** Both create flows end the same way: hold the one-time link, then show it. */
	async function created(personId: string, link: Parameters<typeof holdIssued>[1]) {
		holdIssued(personId, link);
		await goto(resolve('/admin/people/[id]', { id: personId }));
	}

	async function addJournaler(event: SubmitEvent) {
		event.preventDefault();
		working = true;
		error = '';
		try {
			const result = await createJournaler({ display_name: journalerName });
			await created(result.person.id, result.link);
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			working = false;
		}
	}

	async function addViewer(event: SubmitEvent) {
		event.preventDefault();
		working = true;
		error = '';
		try {
			// Default them into the journal's standing audience, so a new Viewer can actually
			// see something the moment they claim their link.
			const audiences = await listAudiences(viewerJournalId);
			const standing = audiences.find((audience) => audience.is_default) ?? audiences[0];
			const result = await createViewer({
				display_name: viewerName,
				journal_id: viewerJournalId,
				audience_ids: standing ? [standing.id] : []
			});
			await created(result.person.id, result.link);
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			working = false;
		}
	}
</script>

<svelte:head><title>{strings.titles.admin}</title></svelte:head>

<main class="mx-auto flex max-w-3xl flex-col gap-6 p-6">
	<h1 class="text-2xl font-semibold">{strings.admin.title}</h1>

	{#if error}
		<p data-testid="admin-error">{error}</p>
	{/if}

	{#if people === null}
		<p>{strings.admin.loading}</p>
	{:else if live.length === 0}
		<p data-testid="admin-people">{strings.admin.noPeople}</p>
	{:else}
		<ul class="flex flex-col gap-3" data-testid="admin-people">
			{#each live as person (person.id)}
				<li class="flex flex-col gap-1">
					<!-- The whole row is one target: no icon-only buttons, labels are words. -->
					<a
						class="flex min-h-touch-lg flex-col justify-center rounded-xl border border-neutral-300 p-4"
						href={resolve('/admin/people/[id]', { id: person.id })}
						data-testid="admin-person-row"
					>
						<span class="text-lg font-semibold">{person.display_name}</span>
						<span class="text-neutral-700">
							{personSummary(person)} · {strings.admin.deviceCount(person.device_count)}
							{#if !person.is_steward}
								· {personLinkSummary(person.latest_link_state)}
							{/if}
						</span>
					</a>
					<!-- Outside the row's own link — nesting an anchor inside it would be invalid
						 markup. Only somebody who writes a journal of their own has one to export. -->
					{#if writtenJournalId(person)}
						<a
							class="flex min-h-touch items-center px-4 underline"
							href={resolve('/admin/journals/[id]/export', {
								id: writtenJournalId(person) as string
							})}
							data-testid="admin-person-export-link"
						>
							{strings.exportArchive.action}
						</a>
					{/if}
				</li>
			{/each}
		</ul>
	{/if}

	<!-- Plain disclosures, not modals: modals are hostile to keyboards and to a phone. -->
	<details class="rounded-xl border border-neutral-300 p-4">
		<summary
			class="flex min-h-touch items-center gap-3 text-lg font-semibold"
			data-testid="admin-add-journaler"
		>
			<span
				class="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-neutral-800 text-white"
				aria-hidden="true"
			>
				<svg
					width="16"
					height="16"
					viewBox="0 0 24 24"
					fill="none"
					stroke="currentColor"
					stroke-width="2.5"
					stroke-linecap="round"
				>
					<path d="M12 5v14" />
					<path d="M5 12h14" />
				</svg>
			</span>
			{strings.admin.addJournaler}
		</summary>
		<form class="mt-4 flex flex-col gap-4" onsubmit={addJournaler}>
			<label class="flex flex-col gap-2">
				<span>{strings.admin.nameLabel}</span>
				<input
					class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
					type="text"
					bind:value={journalerName}
					data-testid="admin-journaler-name"
					required
				/>
			</label>
			<button
				class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
				type="submit"
				disabled={working}
				data-testid="admin-journaler-submit"
			>
				{working ? strings.admin.creating : strings.admin.create}
			</button>
		</form>
	</details>

	<details class="rounded-xl border border-neutral-300 p-4">
		<summary
			class="flex min-h-touch items-center gap-3 text-lg font-semibold"
			data-testid="admin-add-viewer"
		>
			<span
				class="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-neutral-800 text-white"
				aria-hidden="true"
			>
				<svg
					width="16"
					height="16"
					viewBox="0 0 24 24"
					fill="none"
					stroke="currentColor"
					stroke-width="2.5"
					stroke-linecap="round"
				>
					<path d="M12 5v14" />
					<path d="M5 12h14" />
				</svg>
			</span>
			{strings.admin.addViewer}
		</summary>
		<form class="mt-4 flex flex-col gap-4" onsubmit={addViewer}>
			<label class="flex flex-col gap-2">
				<span>{strings.admin.nameLabel}</span>
				<input
					class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
					type="text"
					bind:value={viewerName}
					data-testid="admin-viewer-name"
					required
				/>
			</label>
			<label class="flex flex-col gap-2">
				<span>{strings.admin.journalLabel}</span>
				<select
					class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
					bind:value={viewerJournalId}
					data-testid="admin-viewer-journal"
					required
				>
					{#each journalers as row (row.person.id)}
						<option value={row.journal_id}>{row.person.display_name}</option>
					{/each}
				</select>
			</label>
			<button
				class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
				type="submit"
				disabled={working || journalers.length === 0}
				data-testid="admin-viewer-submit"
			>
				{working ? strings.admin.creating : strings.admin.create}
			</button>
		</form>
	</details>

	<a
		class="flex min-h-touch items-center underline"
		href={resolve('/admin/import')}
		data-testid="admin-import-link"
	>
		{strings.importArchive.title}
	</a>

	{#if removed.length > 0}
		<details class="rounded-xl border border-neutral-300 p-4">
			<summary
				class="flex min-h-touch items-center text-lg font-semibold"
				data-testid="admin-removed-people"
			>
				{strings.admin.removedHeading}
			</summary>
			<p class="mt-4">{strings.admin.removedExplain}</p>
			<ul class="mt-4 flex flex-col gap-3">
				{#each removed as person (person.id)}
					<li>
						<a
							class="flex min-h-touch-lg flex-col justify-center rounded-xl border border-neutral-300 p-4"
							href={resolve('/admin/people/[id]', { id: person.id })}
							data-testid="admin-removed-person-row"
						>
							<span class="text-lg font-semibold">{person.display_name}</span>
							<span class="text-neutral-700">
								{person.removed_at ? strings.admin.removedOn(formatDate(person.removed_at)) : ''}
							</span>
						</a>
					</li>
				{/each}
			</ul>
		</details>
	{/if}
</main>
