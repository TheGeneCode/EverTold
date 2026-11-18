import type { Surface } from '#lib/session.ts';
import type { ClaimResult } from '#lib/api/auth.ts';

/**
 * What the claim link just redeemed was *for*, held across exactly one navigation.
 *
 * `/join` ends with `goto('/')` and it is the root layout's `routeFromRoot` that picks the
 * destination, so the link's purpose has to cross a hop that carries no state of its own. A
 * module-level variable does carry it: `goto` is a client-side SPA navigation and never reloads
 * the page. A `?surface=` query parameter was the alternative and was rejected — it is forgeable
 * by pasting a URL, and it lingers in history after the link is spent.
 *
 * One-shot by construction: `take` clears as it reads, so an intent steers the landing that
 * follows its own claim and nothing after it. A hard refresh clears it too, which is the right
 * answer — a reloaded tab is no longer the moment the link was redeemed, and the person's
 * standing `default_surface` should take back over.
 *
 * Not persisted, deliberately: this is narrower than `CachedAuth.default_surface`, which *is*
 * persisted because it is the family's standing choice.
 */
const ROLE_SURFACES: Record<ClaimResult['role'], Surface> = {
	steward: 'admin',
	journaler: 'journal',
	viewer: 'feed'
};

let pending: Surface | null = null;

/** Remember what this claim link was for. Call immediately before navigating to `/`. */
export function rememberClaimIntent(role: ClaimResult['role']): void {
	pending = ROLE_SURFACES[role];
}

/** Read the pending intent and spend it. `null` when there is none. */
export function takeClaimIntent(): Surface | null {
	const intent = pending;
	pending = null;
	return intent;
}

/** Test seam only: forget any pending intent so each case starts clean. */
export function resetClaimIntent(): void {
	pending = null;
}
