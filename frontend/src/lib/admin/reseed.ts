/**
 * Refresh-safe seeding for admin edit fields.
 *
 * Every admin screen ends a write with a full reload, and a reload that reseeds its edit
 * fields unconditionally silently discards whatever the Steward was typing in an unrelated
 * field at the time. Comparing against the *last-known server value* is what tells an
 * in-flight edit apart from an untouched field: a field still showing what the server last
 * said is safe to reseed, a field showing anything else is the Steward's and must survive.
 * A genuine external change is still picked up, because an untouched field always takes the
 * new value.
 */

/**
 * One field's value after a reload. `previous` is what the server said last time — pass
 * `undefined` on the first load, where there is nothing to have edited yet.
 *
 * For primitives: comparison is by value, so a field holding an object would look edited
 * forever, its freshly-fetched twin never being the same reference. `Object.is` rather than
 * `!==` so a field sitting at NaN — what Svelte gives a cleared `<input type="number">` —
 * can still be recognised as unedited and reseeded, instead of being stuck.
 */
export function reseedValue<T>(current: T, previous: T | undefined, next: T): T {
	return previous !== undefined && !Object.is(current, previous) ? current : next;
}

/**
 * The same rule across a record of edit fields keyed by record id — one rename box per
 * group, per device, and so on. Keys the reload no longer returns are dropped, so a deleted
 * row does not leave its field behind.
 */
export function reseedRecord<T>(
	current: Record<string, string>,
	previous: readonly T[],
	next: readonly T[],
	id: (item: T) => string,
	value: (item: T) => string
): Record<string, string> {
	const previousValues = new Map(previous.map((item) => [id(item), value(item)]));
	return Object.fromEntries(
		next.map((item) => [
			id(item),
			reseedValue(current[id(item)], previousValues.get(id(item)), value(item))
		])
	);
}
