import { flushSync } from 'svelte';

/**
 * Dispatch a pointer event (or the `click` that follows one) as the browser would for a finger.
 * The fields are set by hand so this does not depend on jsdom having a `PointerEvent`.
 */
export function pointer(
	type: string,
	init: { isPrimary?: boolean; button?: number } = {},
	target: Element = document.body
): void {
	const event = new Event(type, { bubbles: true });
	Object.assign(event, { isPrimary: true, button: 0, ...init });
	target.dispatchEvent(event);
	flushSync();
}
