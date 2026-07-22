/**
 * RFC 9562 UUIDv7, generated on the device.
 *
 * `models/base.py:new_id` states the contract this has to honour: phase-5 clients mint ids
 * offline and the server accepts them as-is. So a row keeps one identity from the first
 * offline keystroke through the push that lands it — no id remapping, and therefore no
 * window in which a reference points at a row that does not exist yet.
 *
 * v7 rather than v4 because the layout is time-ordered: ids sort by creation time, which
 * keeps SQLite's b-tree inserts append-only (same reason the server picked it).
 */

/**
 * High-water mark of the last millisecond used -- real, or nudged forward to make room for a
 * same-millisecond counter overflow. `-1` (never a valid Unix millisecond) marks "no id
 * minted yet" so an explicit `now === 0` on the very first call is not mistaken for a repeat
 * of a sentinel value.
 */
let lastMs = -1;
let counter = 0;

export function uuidv7(now: number = Date.now()): string {
	// A clock that steps backward (NTP correction, a suspended VM resuming) must never
	// produce an id that sorts before one already minted, so the timestamp is pinned to the
	// high-water mark rather than trusting `now` directly.
	let ms = now > lastMs ? now : lastMs;
	if (ms === lastMs) {
		counter += 1;
		// rand_a is 12 bits (0-4095). Wrapping the counter back to 0 here would silently
		// reuse a value already emitted this millisecond -- indistinguishable from it once
		// the version/variant bits are OR'd in below, breaking strict ordering between the
		// two ids (only their random tail would then differ). Nudge the clock forward by
		// one millisecond instead once the counter is exhausted.
		if (counter > 0x0fff) {
			ms += 1;
			counter = 0;
		}
	} else {
		counter = 0;
	}
	lastMs = ms;

	const bytes = new Uint8Array(16);
	// 48-bit big-endian Unix milliseconds.
	const msBig = BigInt(ms);
	for (let i = 0; i < 6; i += 1) {
		bytes[i] = Number((msBig >> BigInt(8 * (5 - i))) & 0xffn);
	}

	crypto.getRandomValues(bytes.subarray(6));

	// rand_a (12 bits) carries the same-millisecond counter so ordering stays strict even
	// when Date.now() does not advance between two calls.
	bytes[6] = (counter >> 8) & 0x0f;
	bytes[7] = counter & 0xff;

	// Version 7 in the high nibble of octet 6; RFC 4122 variant in the top bits of octet 8.
	bytes[6] = (bytes[6] & 0x0f) | 0x70;
	bytes[8] = (bytes[8] & 0x3f) | 0x80;

	const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
	return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}
