/** Test/e2e helper only: nothing in the app imports this. */

/** SOI + EOI: parseable, not decodable. For exif.ts unit tests. */
export function bareJpeg(): Uint8Array {
	return new Uint8Array([0xff, 0xd8, 0xff, 0xd9]);
}

/** Splice an APP1 Exif segment carrying only DateTimeOriginal right after a JPEG's SOI. */
export function withExif(
	jpeg: Uint8Array,
	dateTimeOriginal: string,
	options: { littleEndian?: boolean } = {}
): Uint8Array {
	const little = options.littleEndian ?? true;
	if (jpeg[0] !== 0xff || jpeg[1] !== 0xd8) throw new Error('withExif: not a JPEG');
	if (dateTimeOriginal.length !== 19) throw new Error('withExif: date must be 19 chars');

	const segment = new Uint8Array(2 + 2 + 6 + 64);
	const view = new DataView(segment.buffer);
	segment[0] = 0xff;
	segment[1] = 0xe1;
	view.setUint16(2, 72, false);
	segment.set([0x45, 0x78, 0x69, 0x66, 0, 0], 4);

	const t = 10;
	const u16 = (o: number, v: number): void => view.setUint16(t + o, v, little);
	const u32 = (o: number, v: number): void => view.setUint32(t + o, v, little);
	const byte = little ? 0x49 : 0x4d;
	segment[t] = byte;
	segment[t + 1] = byte;
	u16(2, 42);
	u32(4, 8);
	// IFD0: one entry pointing at the ExifIFD.
	u16(8, 1);
	u16(10, 0x8769);
	u16(12, 4);
	u32(14, 1);
	u32(18, 26);
	u32(22, 0);
	// ExifIFD: one entry, DateTimeOriginal.
	u16(26, 1);
	u16(28, 0x9003);
	u16(30, 2);
	u32(32, 20);
	u32(36, 44);
	u32(40, 0);
	for (let i = 0; i < 19; i++) segment[t + 44 + i] = dateTimeOriginal.charCodeAt(i);
	segment[t + 63] = 0;

	const out = new Uint8Array(jpeg.length + segment.length);
	out.set(jpeg.subarray(0, 2), 0);
	out.set(segment, 2);
	out.set(jpeg.subarray(2), 2 + segment.length);
	return out;
}
