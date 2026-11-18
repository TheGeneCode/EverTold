<script lang="ts">
	import { resolve } from '$app/paths';
	import SearchScreen from '#lib/components/SearchScreen.svelte';
	import type { SearchHit } from '#lib/search/types.ts';
	import { strings } from '#lib/strings.ts';

	/**
	 * The Viewer's search. A wrapper, not a second screen: the Journaler's `/find` renders the
	 * same component with different links, so a fix lands on both at once.
	 */
	const readHref = (hit: SearchHit) => resolve('/(viewer)/read/[id]', { id: hit.entry_id });
</script>

<SearchScreen {readHref} homeHref={resolve('/(viewer)/feed')} homeLabel={strings.viewer.readBack} />
