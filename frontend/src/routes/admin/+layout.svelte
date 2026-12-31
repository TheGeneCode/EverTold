<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { logout } from '#lib/api/auth.ts';
	import ShellSwitch from '#lib/components/ShellSwitch.svelte';
	import { guardShell } from '#lib/shell/guard.ts';
	import { strings } from '#lib/strings.ts';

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
	let signingOut = $state(false);

	$effect(() => {
		void guardShell((facts) => facts.is_steward).then((ok) => (allowed = ok));
	});

	async function signOut() {
		if (signingOut) return;
		signingOut = true;
		try {
			try {
				await logout();
			} catch {
				// Already signed out server-side is the same outcome the Steward wanted.
			}
			await goto(resolve('/login'), { replaceState: true });
		} finally {
			signingOut = false;
		}
	}
</script>

{#if allowed}
	<!-- Consistent placement: this header renders identically on every admin screen. Word
	 labels, never icons alone. -->
	<header class="border-b border-neutral-300">
		<!-- Two fixed rows, never one that wraps: leaving this shell (switcher, sign out) and moving
		 within it (the admin links) are different kinds of control, and one shared `flex-wrap`
		 row dropped Sign out alone onto a second line the moment a multi-role Steward's switcher
		 links appeared — a layout that reflowed by who was signed in (UX-PRINCIPLES §10). Each
		 row still wraps internally so 200% font scale cannot overflow it. -->
		<div class="mx-auto flex max-w-3xl flex-wrap items-center gap-4 px-4 pt-4">
			<span class="font-semibold">{strings.appName}</span>
			<!-- Bordered rather than underlined on purpose: the admin links below move *within*
			 this shell, these change app. -->
			<div class="ml-auto flex flex-wrap items-center justify-end gap-4">
				<ShellSwitch current="admin" />
				<button
					class="min-h-touch rounded-xl border border-neutral-400 px-4 disabled:opacity-60"
					onclick={signOut}
					disabled={signingOut}
					data-busy={signingOut ? '' : undefined}
					data-testid="admin-sign-out"
				>
					{signingOut ? strings.busy.signingOut : strings.admin.signOut}
				</button>
			</div>
		</div>
		<nav class="mx-auto flex max-w-3xl flex-wrap items-center gap-4 px-4 pb-2">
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
				href={resolve('/admin/voice')}
				data-testid="nav-voice"
			>
				{strings.admin.navVoice}
			</a>
			<a
				class="flex min-h-touch items-center underline"
				href={resolve('/admin/backups')}
				data-testid="nav-backups"
			>
				{strings.admin.navBackups}
			</a>
			<a
				class="flex min-h-touch items-center underline"
				href={resolve('/about-evertold')}
				data-testid="nav-about-evertold"
			>
				{strings.about.openLink}
			</a>
		</nav>
	</header>

	{@render children()}
{/if}
