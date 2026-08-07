<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { logout } from '$lib/api/auth';
	import { strings } from '$lib/strings';

	let { children } = $props();

	async function signOut() {
		try {
			await logout();
		} catch {
			// Already signed out server-side is the same outcome the Steward wanted.
		}
		await goto(resolve('/login'), { replaceState: true });
	}
</script>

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
