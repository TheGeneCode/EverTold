<script lang="ts">
	// The raw claim URL on this screen is a live credential. It must NEVER be written to
	// localStorage, sessionStorage, the address bar, or a console.log — the server hands it
	// back exactly once, and anywhere it is persisted is somewhere it can leak. If you are
	// here to "make the link survive a refresh": that is the thing re-issuing exists for.
	// The send-by-email path below is the one exception that needs no such care: the server
	// mints and mails the link itself, and this page deliberately never receives the raw URL
	// for that flow — see `sendLinkByEmail`'s own docstring.
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { ApiError } from '#lib/api/client.ts';
	import {
		fetchRemovalImpact,
		giveJournal,
		grantJournal,
		issueLink,
		listDevices,
		listLinks,
		listPeople,
		listPersonGrants,
		qrUrl,
		removePerson,
		renameDevice,
		restorePerson,
		revokeDevice,
		revokeJournal,
		setDefaultSurface,
		type AdminDevice,
		type AdminLink,
		type AdminPerson,
		type IssuedLink,
		type PersonGrant,
		type RemovalImpact
	} from '#lib/api/admin.ts';
	import { patchPersonContact, sendLinkByEmail } from '#lib/api/adminEmail.ts';
	import { takeIssued } from '#lib/admin/issued.svelte.ts';
	import { grantableJournals } from '#lib/admin/grants.ts';
	import { promotionDelivery, promotionExplain } from '#lib/admin/promotion.ts';
	import { reseedRecord } from '#lib/admin/reseed.ts';
	import {
		exportFirstJournalId,
		isRemoved,
		removalBlockedReason,
		removalPermanentlyBlocked,
		removalWarnings
	} from '#lib/admin/removal.ts';
	import {
		deviceStatusLabel,
		linkStatusLabel,
		partitionDevices,
		personRelationshipLines,
		writtenJournalId
	} from '#lib/admin/people.ts';
	import AddSummary from '#lib/components/AddSummary.svelte';
	import { strings } from '#lib/strings.ts';

	const personId = page.params.id ?? '';

	let person = $state<AdminPerson | null>(null);
	let people = $state<AdminPerson[]>([]);
	let links = $state<AdminLink[]>([]);
	let devices = $state<AdminDevice[]>([]);
	let grants = $state<PersonGrant[]>([]);
	let grantJournalId = $state('');
	let granting = $state(false);
	let revokingGrant = $state('');
	let fresh = $state<IssuedLink | null>(null);
	let qr = $state<string | null>(null);
	let copyState = $state<'idle' | 'copied' | 'failed'>('idle');
	let makingJournal = $state(false);
	/** Set when a promotion produced no link, so the screen confirms instead of going silent. */
	let promotedName = $state<string | null>(null);
	let working = $state(false);
	let revoking = $state('');
	let deviceNames = $state<Record<string, string>>({});
	let renaming = $state('');
	let renamedId = $state('');
	let renamedTimer: ReturnType<typeof setTimeout>;
	let impact = $state<RemovalImpact | null>(null);
	let removingPerson = $state(false);
	let restoringPerson = $state(false);
	let sendingEmail = $state(false);
	let emailedTo = $state('');
	let error = $state('');
	let loaded = false;

	$effect(() => {
		if (loaded) return;
		loaded = true;
		// Read-and-clear: if the previous screen just created this person, their one-time
		// link is waiting in memory.
		showIssued(takeIssued(personId));
		void refresh();
	});

	async function refresh() {
		try {
			const [allPeople, personLinks, personDevices, personGrants, personImpact] = await Promise.all(
				[
					// `true`: once this person is removed they are gone from the default listing, and
					// this page finds itself in that array. Without it the screen blanks the instant
					// the removal succeeds — the Steward's own action making the page look broken.
					listPeople(true),
					listLinks(personId),
					listDevices(personId),
					listPersonGrants(personId),
					fetchRemovalImpact(personId)
				]
			);
			people = allPeople;
			person = allPeople.find((candidate) => candidate.id === personId) ?? null;
			links = personLinks;
			// Seed the rename fields from the server's labels, but only for a row the Steward
			// hasn't started typing in — `devices` still holds the *previous* fetch here, which
			// is what tells an in-flight edit apart from an unedited field. Reseeding
			// unconditionally would let an unrelated refresh (revoking a different device, say)
			// silently erase a rename the Steward hasn't saved yet.
			deviceNames = reseedRecord(
				deviceNames,
				devices,
				personDevices,
				(device) => device.id,
				(device) => device.label
			);
			devices = personDevices;
			grants = personGrants;
			impact = personImpact;
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		}
	}

	const grantable = $derived(grantableJournals(people, person, grants));
	const shownDevices = $derived(partitionDevices(devices));

	const surfaceOptions = [
		{ value: null, label: strings.admin.surfaceAuto },
		{ value: 'admin' as const, label: strings.admin.surfaceAdmin },
		{ value: 'journal' as const, label: strings.admin.surfaceJournal },
		{ value: 'feed' as const, label: strings.admin.surfaceFeed }
	];

	const multiRole = $derived((person?.roles.length ?? 0) > 1);

	const writes = $derived(writtenJournalId(person));

	const writesAJournal = $derived(writes !== null);

	const removed = $derived(person !== null && isRemoved(person));

	const warnings = $derived(removalWarnings(impact));

	const blockedReason = $derived(removalBlockedReason(impact));

	const exportFirst = $derived(exportFirstJournalId(impact));

	const hideRemovalSection = $derived(!removed && removalPermanentlyBlocked(impact));

	async function chooseSurface(surface: 'admin' | 'journal' | 'feed' | null) {
		error = '';
		try {
			person = await setDefaultSurface(personId, surface);
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		}
	}

	async function addGrant(event: SubmitEvent) {
		event.preventDefault();
		if (grantJournalId === '' || granting) return;
		granting = true;
		error = '';
		try {
			grants = await grantJournal(personId, grantJournalId);
			grantJournalId = '';
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			granting = false;
		}
	}

	async function removeGrant(journalId: string) {
		if (revokingGrant !== '') return;
		revokingGrant = journalId;
		error = '';
		try {
			grants = await revokeJournal(personId, journalId);
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			revokingGrant = '';
		}
	}

	async function takeOutOfFamily() {
		if (removingPerson || blockedReason !== null) return;
		removingPerson = true;
		error = '';
		try {
			person = await removePerson(personId);
			// Counts and grants change with the removal (their journal is now retired), so the
			// whole page is re-read rather than patched — the same shape `addGrant` uses.
			await refresh();
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			removingPerson = false;
		}
	}

	async function putBackInFamily() {
		if (restoringPerson) return;
		restoringPerson = true;
		error = '';
		try {
			person = await restorePerson(personId);
			await refresh();
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			restoringPerson = false;
		}
	}

	function showIssued(link: IssuedLink | null) {
		fresh = link;
		qr = null;
		copyState = 'idle';
		if (link === null) return;
		qrUrl(link.url)
			.then((dataUri) => (qr = dataUri))
			.catch(() => (qr = null));
	}

	/**
	 * The new journal comes with a fresh claim link, and this page is already the screen that
	 * shows a one-time link — so it is shown in place rather than round-tripped through
	 * `holdIssued`, which exists for the *other* screen navigating here.
	 */
	async function makeJournal() {
		makingJournal = true;
		error = '';
		try {
			const result = await giveJournal(personId);
			person = result.person;
			// `showIssued(null)` clears any stale link and its QR, which is exactly right here:
			// the person is signed in already and there is nothing to show.
			promotedName = result.link === null ? result.person.display_name : null;
			showIssued(result.link);
			await refresh();
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			makingJournal = false;
		}
	}

	async function makeLink() {
		working = true;
		error = '';
		try {
			showIssued(await issueLink(personId, person?.role === 'viewer' ? 'invite' : 'claim'));
			await refresh();
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			working = false;
		}
	}

	async function copyLink() {
		if (fresh === null) return;
		try {
			await navigator.clipboard.writeText(fresh.url);
			copyState = 'copied';
		} catch {
			// `navigator.clipboard` is undefined in any insecure context — which is the ordinary
			// way this app is reached on the family LAN — not just older WebKit. Selecting the
			// text is the fallback so the Steward can still copy by hand; the button must not
			// claim "Copied" when it didn't happen.
			const field = document.querySelector<HTMLInputElement>('[data-testid="link-url"]');
			field?.select();
			copyState = 'failed';
		}
	}

	async function signOutDevice(deviceId: string) {
		revoking = deviceId;
		error = '';
		try {
			const revoked = await revokeDevice(deviceId);
			if (revoked.is_current) {
				// The session cookie authenticating this very page was just revoked, so `refresh()`
				// below would 401 — same as `SettingsSheet`'s own `signOut()`, leave for `/login`
				// instead of letting that failure paint over the revoke with a generic error banner.
				await goto(resolve('/login'), { replaceState: true });
				return;
			}
			await refresh();
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			revoking = '';
		}
	}

	async function saveDeviceRename(device: AdminDevice) {
		renaming = device.id;
		error = '';
		try {
			const saved = await renameDevice(device.id, deviceNames[device.id] ?? device.label);
			// Adopt what the server actually stored: `DevicePatch` strips whitespace, so the
			// typed text and the stored label can differ. Without this the field would look
			// like a still-unsaved edit to every later `refresh()` and would sit on the
			// untrimmed text forever, quietly disagreeing with the server.
			deviceNames = { ...deviceNames, [device.id]: saved.label };
			await refresh();
			renamedId = device.id;
			// Clears itself: a confirmation that never leaves stops reading as confirmation.
			clearTimeout(renamedTimer);
			renamedTimer = setTimeout(() => {
				if (renamedId === device.id) renamedId = '';
			}, 3000);
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			renaming = '';
		}
	}

	async function emailLink() {
		if (!person?.email) return;
		sendingEmail = true;
		error = '';
		emailedTo = '';
		try {
			const result = await sendLinkByEmail(personId, person.role === 'viewer' ? 'invite' : 'claim');
			emailedTo = result.to;
			await refresh();
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			sendingEmail = false;
		}
	}

	async function saveContactEmail(value: string) {
		error = '';
		try {
			person = await patchPersonContact(personId, { email: value.trim() === '' ? null : value });
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		}
	}

	async function toggleNotify(kind: 'nudge' | 'digest' | 'answered' | 'asked', value: boolean) {
		error = '';
		try {
			person = await patchPersonContact(personId, { [kind]: value });
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		}
	}
</script>

<svelte:head><title>{strings.titles.person}</title></svelte:head>

<main class="mx-auto flex max-w-3xl flex-col gap-8 p-6">
	{#if error}
		<p data-testid="admin-error">{error}</p>
	{/if}

	{#if person === null}
		<p data-busy>{strings.admin.loading}</p>
	{:else}
		<header class="flex flex-col gap-1">
			<h1 class="text-2xl font-semibold" data-testid="person-name">{person.display_name}</h1>
			<!-- Only somebody who writes has a pile to curate; a journal they were invited to
				 *read* has no admin surface of its own. -->
			{#if writes}
				<a
					class="flex min-h-touch items-center underline"
					href={resolve('/admin/journals/[id]/prompts', { id: writes })}
					data-testid="person-prompts-link"
				>
					{strings.adminPrompts.navLink}
				</a>
				<a
					class="flex min-h-touch items-center underline"
					href={resolve('/admin/journals/[id]/facts', { id: writes })}
					data-testid="person-facts-link"
				>
					{strings.facts.navLink}
				</a>
			{/if}
			<ul class="flex flex-col gap-1 text-neutral-700" data-testid="person-relationships">
				{#each personRelationshipLines(person) as label, index (index)}
					<li>{label}</li>
				{/each}
			</ul>
		</header>
	{/if}

	<!-- Before anything else on the page: somebody opening a removed person's screen is told
		 why every control below behaves the way it does. -->
	{#if removed && person}
		<p
			class="rounded-xl border-2 border-neutral-800 bg-neutral-100 p-4 text-lg"
			data-testid="person-removed-banner"
		>
			{strings.admin.personRemovedBanner(person.display_name)}
		</p>
	{/if}

	{#if promotedName}
		<p
			class="rounded-xl border-2 border-neutral-800 bg-neutral-100 p-4 text-lg"
			data-testid="give-journal-done"
		>
			{strings.admin.giveJournalDone(promotedName)}
		</p>
	{/if}

	{#if person && !writesAJournal}
		<section class="flex flex-col gap-4">
			<h2 class="text-xl font-semibold">{strings.admin.giveJournalHeading}</h2>
			<p class="text-neutral-700" data-testid="give-journal-explain">
				{promotionExplain(person)}
			</p>
			<p class="text-neutral-700" data-testid="give-journal-delivery">
				{promotionDelivery(person, devices)}
			</p>
			<button
				class="min-h-touch-lg w-full rounded-xl border border-neutral-400 text-lg disabled:opacity-60"
				onclick={makeJournal}
				disabled={makingJournal}
				data-busy={makingJournal ? '' : undefined}
				data-testid="person-give-journal"
			>
				{makingJournal ? strings.admin.giveJournalWorking : strings.admin.giveJournal}
			</button>
		</section>
	{/if}

	{#if person && multiRole}
		<section class="flex flex-col gap-4">
			<h2 class="text-xl font-semibold">{strings.admin.surfaceHeading}</h2>
			<p class="text-neutral-700">{strings.admin.surfaceExplain(person.display_name)}</p>
			<div class="flex flex-col gap-2" role="radiogroup" aria-label={strings.admin.surfaceHeading}>
				{#each surfaceOptions as option (option.value ?? 'auto')}
					<label class="flex min-h-touch items-center gap-3">
						<input
							type="radio"
							name="default-surface"
							checked={person.default_surface === option.value}
							onchange={() => chooseSurface(option.value)}
							data-testid={`surface-${option.value ?? 'auto'}`}
						/>
						<span>{option.label}</span>
					</label>
				{/each}
			</div>
		</section>
	{/if}

	<section class="flex flex-col gap-4">
		<h2 class="text-xl font-semibold">{strings.admin.linkHeading}</h2>

		{#if fresh}
			<p>{strings.admin.linkExplain}</p>
			<!-- A readonly input, not a <code> block: this is selectable and copyable on iOS.
				 Wrapped in a real <label> rather than given an aria-label — axe reported this
				 field as unlabelled (critical), and the Steward reading it with a screen reader
				 needs to hear what the box holds, not just that there is a box. -->
			<label class="flex flex-col gap-2">
				<span>{strings.admin.linkFieldLabel}</span>
				<input
					class="min-h-touch w-full rounded-xl border border-neutral-400 px-4 text-lg"
					type="text"
					readonly
					value={fresh.url}
					data-testid="link-url"
				/>
			</label>
			<button
				class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white"
				onclick={copyLink}
				data-testid="link-copy"
			>
				{copyState === 'copied' ? strings.admin.copied : strings.admin.copy}
			</button>
			{#if copyState === 'failed'}
				<p data-testid="link-copy-failed">{strings.admin.copyFailed}</p>
			{/if}
			<p>{strings.admin.linkOnlyShownNow}</p>
			{#if qr}
				<img class="h-52 w-52" src={qr} alt={strings.admin.qrAlt} data-testid="link-qr" />
			{/if}
		{:else}
			{#if links.length === 0}
				<p>{strings.admin.linkNone}</p>
			{:else}
				<ul class="flex flex-col gap-2">
					{#each links as link (link.id)}
						<li data-testid="link-history-row">{linkStatusLabel(link)}</li>
					{/each}
				</ul>
			{/if}
			<!-- The warning is always visible, before the tap: this action cannot be undone,
				 so a confirm dialog after the fact would be the wrong shape. -->
			{#if links.length > 0}
				<p>{strings.admin.reissueWarning}</p>
			{/if}
			<button
				class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
				onclick={makeLink}
				disabled={working}
				data-busy={working ? '' : undefined}
				data-testid={links.length > 0 ? 'link-reissue' : 'link-issue'}
			>
				{working
					? strings.busy.creating
					: links.length > 0
						? strings.admin.reissue
						: strings.admin.issue}
			</button>
			<button
				class="min-h-touch w-full rounded-xl border border-neutral-400 disabled:opacity-60"
				onclick={emailLink}
				disabled={sendingEmail || !person?.email}
				data-busy={sendingEmail ? '' : undefined}
				data-testid="link-send-email"
			>
				{sendingEmail ? strings.admin.sendingEmail : strings.admin.linkSendEmail}
			</button>
			{#if !person?.email}
				<p>{strings.admin.linkNoAddress(person?.display_name ?? '')}</p>
			{/if}
			{#if emailedTo}
				<p data-testid="link-emailed">{strings.admin.linkEmailed(emailedTo)}</p>
			{/if}
		{/if}
	</section>

	<section class="flex flex-col gap-4">
		<h2 class="text-xl font-semibold">{strings.admin.contactHeading}</h2>

		{#if person}
			{#if person.is_steward}
				<div class="flex flex-col gap-1">
					<span>{strings.admin.contactEmailLabel}</span>
					<p data-testid="person-email">{person.email ?? strings.admin.contactStewardEmailNone}</p>
					<p class="text-neutral-600">{strings.admin.contactStewardEmailHint}</p>
				</div>
			{:else}
				<label class="flex flex-col gap-1">
					<span>{strings.admin.contactEmailLabel}</span>
					<input
						class="min-h-touch w-full rounded-xl border border-neutral-400 px-4 text-lg"
						type="email"
						value={person.email ?? ''}
						onchange={(event) => saveContactEmail((event.target as HTMLInputElement).value)}
						data-testid="person-email"
					/>
				</label>
			{/if}
			<label class="flex min-h-touch items-center gap-2">
				<input
					type="checkbox"
					checked={person.nudge}
					onchange={(event) => toggleNotify('nudge', (event.target as HTMLInputElement).checked)}
					data-testid="person-notify-nudge"
				/>
				<span>{strings.admin.notifyNudges}</span>
			</label>
			<label class="flex min-h-touch items-center gap-2">
				<input
					type="checkbox"
					checked={person.digest}
					onchange={(event) => toggleNotify('digest', (event.target as HTMLInputElement).checked)}
					data-testid="person-notify-digest"
				/>
				<span>{strings.admin.notifyDigest}</span>
			</label>
			<label class="flex min-h-touch items-center gap-2">
				<input
					type="checkbox"
					checked={person.answered}
					onchange={(event) => toggleNotify('answered', (event.target as HTMLInputElement).checked)}
					data-testid="person-notify-answered"
				/>
				<span>{strings.admin.notifyAnswers}</span>
			</label>
			<label class="flex min-h-touch items-center gap-2">
				<input
					type="checkbox"
					checked={person.asked}
					onchange={(event) => toggleNotify('asked', (event.target as HTMLInputElement).checked)}
					data-testid="person-notify-asked"
				/>
				<span>{strings.admin.notifyAsked}</span>
			</label>
			<p class="text-neutral-700">{strings.admin.notifyExplain}</p>
		{/if}
	</section>

	<section class="flex flex-col gap-4">
		<h2 class="text-xl font-semibold">{strings.admin.grantsHeading}</h2>

		{#if grants.length === 0}
			<p data-testid="grant-empty">{strings.admin.grantsNone(person?.display_name ?? '')}</p>
		{:else}
			<ul class="flex flex-col gap-3">
				{#each grants as grant (grant.journal_id)}
					<li
						class="flex flex-col gap-2 rounded-xl border border-neutral-300 p-4"
						data-testid="grant-row"
					>
						<span class="text-lg">{strings.admin.grantsRow(grant.journaler_display_name)}</span>
						<!-- The warning is above the tap, not a dialog after it: §7 forbids modal
							 confirmations, and this is the one sentence that makes the action safe to
							 take — nothing anybody wrote is touched. -->
						<span class="text-neutral-700">{strings.admin.grantRevokeExplain}</span>
						<button
							class="min-h-touch w-full rounded-xl border border-neutral-400 disabled:opacity-60"
							onclick={() => removeGrant(grant.journal_id)}
							disabled={revokingGrant === grant.journal_id}
							data-busy={revokingGrant === grant.journal_id ? '' : undefined}
							data-testid="grant-revoke"
						>
							{revokingGrant === grant.journal_id
								? strings.admin.grantRevoking
								: strings.admin.grantRevoke}
						</button>
					</li>
				{/each}
			</ul>
		{/if}

		<!-- A plain disclosure, not a modal — the same pattern the people list uses for its
			 two create forms. -->
		<details class="rounded-xl border border-neutral-300 p-4">
			<AddSummary testid="grant-add" label={strings.admin.grantAdd} />
			{#if grantable.length === 0}
				<p class="mt-4" data-testid="grant-none-to-add">{strings.admin.grantNoneToAdd}</p>
			{:else}
				<form class="mt-4 flex flex-col gap-4" onsubmit={addGrant} data-testid="grant-add-form">
					<label class="flex flex-col gap-2">
						<span>{strings.admin.grantJournalLabel}</span>
						<select
							class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
							bind:value={grantJournalId}
							data-testid="grant-journal"
							required
						>
							{#each grantable as journal (journal.journal_id)}
								<option value={journal.journal_id}>{journal.journaler_display_name}</option>
							{/each}
						</select>
					</label>
					<button
						class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
						type="submit"
						disabled={granting}
						data-busy={granting ? '' : undefined}
						data-testid="grant-submit"
					>
						{granting ? strings.admin.grantWorking : strings.admin.grantSubmit}
					</button>
				</form>
			{/if}
		</details>
	</section>

	<section class="flex flex-col gap-4">
		<h2 class="text-xl font-semibold">{strings.admin.devicesHeading}</h2>

		{#if devices.length === 0}
			<p data-testid="device-empty">{strings.admin.noDevices}</p>
		{:else}
			{#if shownDevices.live.length === 0}
				<p data-testid="device-none-live">{strings.admin.noLiveDevices}</p>
			{:else}
				<ul class="flex flex-col gap-3">
					{#each shownDevices.live as device (device.id)}
						<li
							class="flex flex-col gap-2 rounded-xl border border-neutral-300 p-4"
							data-testid="device-row"
						>
							<label class="flex flex-col gap-2">
								<span class="sr-only">{strings.admin.deviceRenameLabel}</span>
								<input
									class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
									type="text"
									bind:value={deviceNames[device.id]}
									data-testid="device-name"
								/>
							</label>
							<button
								class="min-h-touch w-full rounded-xl border border-neutral-400 disabled:opacity-60"
								onclick={() => saveDeviceRename(device)}
								disabled={renaming === device.id || !(deviceNames[device.id] ?? '').trim()}
								data-busy={renaming === device.id ? '' : undefined}
								data-testid="device-rename-save"
							>
								{renaming === device.id
									? strings.admin.deviceRenameSaving
									: strings.admin.deviceRename}
							</button>
							{#if renamedId === device.id}
								<p data-testid="device-renamed">{strings.admin.deviceRenamed}</p>
							{/if}
							<span class="text-neutral-700">{deviceStatusLabel(device)}</span>
							{#if device.is_current}
								<span>{strings.admin.revokeCurrent}</span>
							{/if}
							<button
								class="min-h-touch w-full rounded-xl border border-neutral-400 disabled:opacity-60"
								onclick={() => signOutDevice(device.id)}
								disabled={revoking === device.id}
								data-busy={revoking === device.id ? '' : undefined}
								data-testid="device-revoke"
							>
								{revoking === device.id ? strings.admin.revoking : strings.admin.revoke}
							</button>
							<span class="text-neutral-700">{strings.admin.revokeExplain}</span>
						</li>
					{/each}
				</ul>
			{/if}

			{#if shownDevices.previous.length > 0}
				<details class="rounded-xl border border-neutral-300 p-4">
					<summary
						class="flex min-h-touch items-center text-lg font-semibold"
						data-testid="device-previous-disclose"
					>
						{strings.admin.devicesPrevious(shownDevices.previous.length)}
					</summary>
					<ul class="mt-4 flex flex-col gap-3">
						{#each shownDevices.previous as device (device.id)}
							<li
								class="flex flex-col gap-1 rounded-xl border border-neutral-300 p-4"
								data-testid="device-previous-row"
							>
								<span class="text-lg">{device.label}</span>
								<span class="text-neutral-700" data-testid="device-revoked">
									{strings.admin.deviceRevoked}
								</span>
							</li>
						{/each}
					</ul>
				</details>
			{/if}
		{/if}
	</section>

	{#if !hideRemovalSection}
		<section class="flex flex-col gap-4">
			<h2 class="text-xl font-semibold">
				{removed ? strings.admin.removedHeading : strings.admin.removeHeading}
			</h2>

			{#if removed && person}
				<p>{strings.admin.removedExplain}</p>
				<p class="text-neutral-700">{strings.admin.restoreNote}</p>
				<button
					class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
					onclick={putBackInFamily}
					disabled={restoringPerson}
					data-busy={restoringPerson ? '' : undefined}
					data-testid="person-restore"
				>
					{restoringPerson
						? strings.admin.restoreWorking
						: strings.admin.restoreButton(person.display_name)}
				</button>
			{:else if person}
				<p>{strings.admin.removeExplain(person.display_name)}</p>

				{#if blockedReason}
					<p class="text-lg" data-testid="person-remove-blocked">{blockedReason}</p>
				{:else}
					<!-- A plain disclosure, like every other control on this screen. The warnings live
					 INSIDE it, above the button: §7 forbids modal confirmations, so the only place
					 the consequences can be read is next to the thing that causes them. -->
					<details class="rounded-xl border border-neutral-300 p-4">
						<summary
							class="flex min-h-touch items-center text-lg font-semibold"
							data-testid="person-remove-disclose"
						>
							{strings.admin.removeDisclose}
						</summary>

						{#if warnings.length > 0}
							<div class="mt-4 flex flex-col gap-2 rounded-xl border-2 border-neutral-800 p-4">
								<h3 class="text-lg font-semibold">{strings.admin.removeWritesHeading}</h3>
								<ul class="flex flex-col gap-2" data-testid="person-remove-warnings">
									{#each warnings as warning (warning)}
										<li>{warning}</li>
									{/each}
								</ul>
							</div>
						{/if}

						{#if exportFirst}
							<p class="mt-4">{strings.admin.removeExportFirst}</p>
							<a
								class="mt-2 flex min-h-touch items-center underline"
								href={resolve('/admin/journals/[id]/export', { id: exportFirst })}
								data-testid="person-remove-export"
							>
								{strings.admin.removeExportAction}
							</a>
						{/if}

						<button
							class="mt-4 min-h-touch-lg w-full rounded-xl border-2 border-neutral-800 text-lg disabled:opacity-60"
							onclick={takeOutOfFamily}
							disabled={removingPerson}
							data-busy={removingPerson ? '' : undefined}
							data-testid="person-remove"
						>
							{removingPerson
								? strings.admin.removeWorking
								: strings.admin.removeButton(person.display_name)}
						</button>
					</details>
				{/if}
			{/if}
		</section>
	{/if}
</main>
