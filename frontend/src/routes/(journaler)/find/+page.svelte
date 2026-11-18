<script lang="ts">
	import { resolve } from '$app/paths';
	import SearchScreen from '#lib/components/SearchScreen.svelte';
	import type { SearchHit } from '#lib/search/types.ts';
	import { strings } from '#lib/strings.ts';

	/**
	 * The Journaler's search — the same `SearchScreen` the Viewer gets, pointed at this shell's
	 * own reading view and allowed to show drafts, because a writer looking for a story of theirs
	 * is often looking for the one they have not finished.
	 *
	 * It lives at `/find`, not `/search`: route groups do not change the URL, so both shells
	 * naming their page `search` would collide at one path. `/search` went to the Viewer, whose
	 * shell has a search *tab* and therefore an address a reader may see; the writer reaches this
	 * one through a button and a field, never by typing it.
	 */
	const readHref = (hit: SearchHit) => resolve('/(journaler)/entries/[id]', { id: hit.entry_id });
</script>

<SearchScreen
	{readHref}
	homeHref={resolve('/(journaler)/journal')}
	homeLabel={strings.journal.backToJournal}
	showDraftBadge
/>
