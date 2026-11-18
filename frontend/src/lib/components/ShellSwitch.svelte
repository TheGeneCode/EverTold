<script lang="ts">
	import { resolve } from '$app/paths';
	import { authState } from '#lib/boot/authState.svelte.ts';
	import { LANDING_ROUTE_ID, type Surface } from '#lib/session.ts';
	import { factsFrom, otherSurfaces } from '#lib/shell/surfaces.ts';
	import { strings } from '#lib/strings.ts';

	/**
	 * Worded links to every other app this person holds — the one control for it, in all three
	 * shells (UX-PRINCIPLES §7: never a dead end; §22: worded, ≥48px, no hamburger).
	 *
	 * A header control, never a sixth bottom tab: the bar already carries four tabs and a
	 * conditional fifth, and a sixth reflows at 200% font scale (docs/UX-AUDIT.md finding #2).
	 * Both headers that host it are `flex-wrap` for exactly that reason.
	 *
	 * Derived from `authState` rather than copied at mount, so a grant given or a journal
	 * received while the app is open appears on the next foreground with no relaunch
	 * (`#lib/boot/identity.ts::refreshIdentity`). Renders nothing at all when the person holds
	 * only this one surface, which is every ordinary Journaler, Viewer and Steward.
	 */
	let { current, omit = [] }: { current: Surface; omit?: readonly Surface[] } = $props();

	const links = $derived.by(() => {
		const facts = factsFrom(authState.current);
		return facts === null ? [] : otherSurfaces(current, facts, omit);
	});
</script>

{#each links as link (link.surface)}
	<a
		class="flex min-h-touch items-center rounded-xl border border-neutral-400 px-4"
		href={resolve(LANDING_ROUTE_ID[link.route])}
		data-testid="shell-switch-{link.surface}"
	>
		{strings.shellSwitch[link.surface]}
	</a>
{/each}
