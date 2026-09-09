<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { logout } from '$lib/api/auth';
	import ShellSwitch from '$lib/components/ShellSwitch.svelte';
	import { guardShell } from '$lib/shell/guard';
	import { strings } from '$lib/strings';

	let { children } = $props();
	/**
	 * Gates the whole shell, not just the sign-out button — unlike `SettingsSheet`'s
	 * `{#if isSteward}`, this page's nav links and backend calls are steward-only too, and a
	 * stale bookmark, browser back/forward, or a pasted URL must never let a Journaler or Viewer
	 * see them, even for a frame. Root `+layout.svelte`'s boot redirect only fires once per app
	 * load and only for `/`, so a signed-in non-Steward reaching `/admin` directly falls through
	 * it untouched — this is the only check left to stop them.
	 */
	let allowed = $state(false);

	$effect(() => {
		void guardShell((facts) => facts.is_steward).then((ok) => (allowed = ok));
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
			<!-- After the admin's own links, so this shell's navigation stays grouped and the
			 switcher reads as leaving it. Bordered rather than underlined on purpose: the five
			 links above move *within* this shell, these change app. The sign-out button's
			 `ml-auto` keeps it hard right of whatever renders here, and the nav is `flex-wrap`,
			 so added links wrap instead of overflowing at 200% font scale. -->
			<ShellSwitch current="admin" />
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
