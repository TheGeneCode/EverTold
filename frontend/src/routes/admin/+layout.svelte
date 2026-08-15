<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { fetchMe, logout } from '$lib/api/auth';
	import { ApiError } from '$lib/api/client';
	import { listJournals } from '$lib/api/journals';
	import { landingRouteFor } from '$lib/session';
	import { strings } from '$lib/strings';
	import { db } from '$lib/sync/db';
	import { readAuth } from '$lib/sync/session';

	let { children } = $props();
	/**
	 * Gates the whole shell, not just the sign-out button — unlike `SettingsSheet`'s
	 * `{#if isSteward}`, this page's nav links and backend calls are steward-only too, and a
	 * stale bookmark, browser back/forward, or a pasted URL must never let a Journaler or Viewer
	 * see them, even for a frame. Root `+layout.svelte`'s boot redirect only fires once per app
	 * load and only for `/`, so a signed-in non-Steward reaching `/admin` directly falls through
	 * it untouched — this is the only check left to stop them.
	 *
	 * Asks the server fresh rather than trusting the cached session (`readAuth`): `/login` hands
	 * off to `/admin` via `adoptIdentity` alone, which never writes that cache, so a Steward who
	 * has just signed in would otherwise fail this guard the same way an intruder should. The
	 * every-admin-screen network calls this shell already makes (`listPeople`, etc.) mean a
	 * round trip here costs nothing new.
	 */
	let allowed = $state(false);

	async function checkAccess(): Promise<void> {
		try {
			const [person, journals] = await Promise.all([fetchMe(), listJournals()]);
			if (person.is_steward) {
				allowed = true;
				return;
			}
			const to = landingRouteFor({
				is_steward: false,
				has_own_journal: journals.some((journal) => journal.journaler_person_id === person.id),
				has_grants: journals.some((journal) => journal.journaler_person_id !== person.id)
			});
			await goto(resolve(to), { replaceState: true });
		} catch (error) {
			// A genuine "no" (401) has nowhere safe to stay. A dropped connection (status 0) falls
			// back to the last server answer, same rule `bootStatus` follows at boot — a Steward
			// mid-task on a flaky link should not be bounced out by one failed request.
			if (error instanceof ApiError && error.status === 0) {
				const auth = await readAuth(db);
				if (auth?.is_steward) {
					allowed = true;
					return;
				}
			}
			await goto(resolve('/login'), { replaceState: true });
		}
	}

	$effect(() => {
		void checkAccess();
	});

	async function signOut() {
		try {
			await logout();
		} catch {
			// Already signed out server-side is the same outcome the Steward wanted.
		}
		await goto(resolve('/login'), { replaceState: true });
	}
</script>

{#if allowed}
	<!-- Consistent placement: this header renders identically on every admin screen. Word
	 labels, never icons alone. -->
	<header class="border-b border-neutral-300">
		<nav class="mx-auto flex max-w-3xl flex-wrap items-center gap-4 p-4">
			<span class="font-semibold">{strings.appName}</span>
			<a class="flex min-h-touch items-center underline" href={resolve('/admin')}>
				{strings.admin.navPeople}
			</a>
			<a class="flex min-h-touch items-center underline" href={resolve('/admin/audiences')}>
				{strings.admin.navGroups}
			</a>
			<a
				class="flex min-h-touch items-center underline"
				href={resolve('/admin/install')}
				data-testid="nav-install"
			>
				{strings.admin.navInstall}
			</a>
			<a
				class="flex min-h-touch items-center underline"
				href={resolve('/admin/email')}
				data-testid="nav-email"
			>
				{strings.admin.navEmail}
			</a>
			<a
				class="flex min-h-touch items-center underline"
				href={resolve('/admin/backups')}
				data-testid="nav-backups"
			>
				{strings.admin.navBackups}
			</a>
			<button
				class="ml-auto min-h-touch rounded-xl border border-neutral-400 px-4"
				onclick={signOut}
				data-testid="admin-sign-out"
			>
				{strings.admin.signOut}
			</button>
		</nav>
	</header>

	{@render children()}
{/if}
