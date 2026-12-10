/** How much of a file is read looking for EXIF. APP1 is near the start; 256 KiB is generous. */
export const EXIF_SCAN_BYTES = 256 * 1024;

const MAX_IFD_ENTRIES = 512;
const EXIF_HEADER = [0x45, 0x78, 0x69, 0x66, 0, 0];

class Reader {
	readonly view: DataView;
	little = false;

	constructor(bytes: Uint8Array) {
		this.view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
	}

	has(offset: number, n: number): boolean {
		return Number.isInteger(offset) && offset >= 0 && offset + n <= this.view.byteLength;
	}

	u8(offset: number): number | null {
		return this.has(offset, 1) ? this.view.getUint8(offset) : null;
	}

	u16(offset: number, little = this.little): number | null {
		return this.has(offset, 2) ? this.view.getUint16(offset, little) : null;
	}

	u32(offset: number): number | null {
		return this.has(offset, 4) ? this.view.getUint32(offset, this.little) : null;
	}
}

function findTag(r: Reader, ifd: number, tag: number): number | null {
	const n = r.u16(ifd);
	if (n === null) return null;
	for (let i = 0; i < Math.min(n, MAX_IFD_ENTRIES); i++) {
		const entry = ifd + 2 + 12 * i;
		if (r.u16(entry) === tag) return r.has(entry, 12) ? entry : null;
	}
	return null;
}

function parseDate(text: string): string | null {
	const m = /^(\d{4}):(\d{2}):(\d{2})[ T]/.exec(text);
	if (!m) return null;
	const y = Number(m[1]);
	const mo = Number(m[2]);
	const d = Number(m[3]);
	if (y < 1826 || y > 9999 || mo < 1 || mo > 12) return null;
	const days = new Date(Date.UTC(y, mo, 0)).getUTCDate();
	if (d < 1 || d > days) return null;
	return `${m[1]}-${m[2]}-${m[3]}`;
}

function parseTiff(r: Reader, t: number): string | null {
	const order = r.u16(t, false);
	if (order === 0x4949) r.little = true;
	else if (order === 0x4d4d) r.little = false;
	else return null;
	if (r.u16(t + 2) !== 42) return null;
	const ifd0Off = r.u32(t + 4);
	if (ifd0Off === null) return null;
	const exifPtr = findTag(r, t + ifd0Off, 0x8769);
	if (exifPtr === null) return null;
	const exifOff = r.u32(exifPtr + 8);
	if (exifOff === null) return null;
	const entry = findTag(r, t + exifOff, 0x9003);
	if (entry === null) return null;
	const count = r.u32(entry + 4);
	if (r.u16(entry + 2) !== 2 || count === null || count < 19) return null;
	const valueOff = r.u32(entry + 8);
	if (valueOff === null) return null;
	const start = t + valueOff;
	if (!r.has(start, 19)) return null;
	let text = '';
	for (let i = 0; i < 19; i++) text += String.fromCharCode(r.view.getUint8(start + i));
	return parseDate(text);
}

/** `YYYY-MM-DD` from a JPEG's DateTimeOriginal, or null. Never throws. */
export function exifTakenDate(bytes: ArrayBuffer | Uint8Array): string | null {
	try {
		const r = new Reader(bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes));
		if (r.u8(0) !== 0xff || r.u8(1) !== 0xd8) return null;
		let offset = 2;
		for (;;) {
			if (r.u8(offset) !== 0xff) return null;
			const marker = r.u8(offset + 1);
			if (marker === null || marker === 0xda || marker === 0xd9) return null;
			const len = r.u16(offset + 2, false);
			if (len === null || len < 2) return null;
			if (marker === 0xe1 && EXIF_HEADER.every((b, i) => r.u8(offset + 4 + i) === b)) {
				return parseTiff(r, offset + 10);
			}
			offset += 2 + len;
		}
	} catch {
		// A reader bug must never block adding a photo.
		return null;
	}
}

/** Reads the head of `file` and calls `exifTakenDate`. Never rejects (returns null). */
export async function readTakenDate(file: Blob): Promise<string | null> {
	try {
		return exifTakenDate(await file.slice(0, EXIF_SCAN_BYTES).arrayBuffer());
	} catch {
		return null;
	}
}
