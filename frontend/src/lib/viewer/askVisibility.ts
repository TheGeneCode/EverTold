import type { PromptVisibility } from '#lib/api/prompts.ts';
import { strings } from '#lib/strings.ts';

/**
 * The asker's audience control, as copy.
 *
 * Same shape as `viewer/asks.ts` and `journaler/entryDisplay.ts`: this module chooses which
 * sentence applies, it never authors one. Every string lives in `strings.ts`.
 */

export interface AskVisibilityOption {
	value: PromptVisibility;
	label: string;
	hint: string;
}

/**
 * Both options, public first.
 *
 * Public leads because it is the default and because it is the one that makes the family's
 * questions visible to each other — the reason this control exists. Private is the deliberate
 * second choice, and its copy names the Journaler rather than saying "private", so the reader
 * knows exactly who is on the other side of it.
 */
export function askVisibilityOptions(journalerName: string): AskVisibilityOption[] {
	return [
		{
			value: 'public',
			label: strings.viewer.askWhoPublic,
			hint: strings.viewer.askWhoPublicHint
		},
		{
			value: 'private',
			label: strings.viewer.askWhoPrivate(journalerName),
			hint: strings.viewer.askWhoPrivateHint(journalerName)
		}
	];
}
