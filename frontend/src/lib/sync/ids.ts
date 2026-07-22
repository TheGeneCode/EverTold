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

/** Guards against two ids in the same millisecond colliding on their random tail. */
let lastMs = 0;
let counter = 0;

export function uuidv7(now: number = Date.now()): string {
	if (now === lastMs) counter += 1;
	else {
		lastMs = now;
		counter = 0;
	}

	const bytes = new Uint8Array(16);
	// 48-bit big-endian Unix milliseconds.
	const ms = BigInt(now);
	for (let i = 0; i < 6; i += 1) {
		bytes[i] = Number((ms >> BigInt(8 * (5 - i))) & 0xffn);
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
