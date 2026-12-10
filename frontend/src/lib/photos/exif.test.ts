import { describe, expect, it } from 'vitest';
import { exifTakenDate, readTakenDate } from '#lib/photos/exif.ts';
import { bareJpeg, withExif } from '#lib/photos/exifFixture.ts';

const D = '1998:06:20 14:03:00';

describe('exifTakenDate', () => {
	it('reads little-endian', () => {
		expect(exifTakenDate(withExif(bareJpeg(), D))).toBe('1998-06-20');
	});

	it('reads big-endian', () => {
		expect(exifTakenDate(withExif(bareJpeg(), D, { littleEndian: false }))).toBe('1998-06-20');
	});

	it('skips a non-Exif APP1 first', () => {
		const exif = withExif(bareJpeg(), D);
		const xmp = new TextEncoder().encode('http://ns.adobe.com/xap/1.0/\0');
		const seg = new Uint8Array(4 + xmp.length);
		seg.set([0xff, 0xe1, 0, 2 + xmp.length]);
		seg.set(xmp, 4);
		const out = new Uint8Array(exif.length + seg.length);
		out.set(exif.subarray(0, 2));
		out.set(seg, 2);
		out.set(exif.subarray(2), 2 + seg.length);
		expect(exifTakenDate(out)).toBe('1998-06-20');
	});

	it('returns null without EXIF', () => {
		expect(exifTakenDate(bareJpeg())).toBeNull();
	});

	it('returns null for non-JPEG input', () => {
		expect(exifTakenDate(new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a]))).toBeNull();
		expect(exifTakenDate(new ArrayBuffer(0))).toBeNull();
	});

	it('rejects the zero date', () => {
		expect(exifTakenDate(withExif(bareJpeg(), '0000:00:00 00:00:00'))).toBeNull();
	});

	it('rejects impossible dates', () => {
		expect(exifTakenDate(withExif(bareJpeg(), '2001:02:29 10:00:00'))).toBeNull();
		expect(exifTakenDate(withExif(bareJpeg(), '1999:13:01 10:00:00'))).toBeNull();
	});

	it('accepts a leap day', () => {
		expect(exifTakenDate(withExif(bareJpeg(), '2000:02:29 10:00:00'))).toBe('2000-02-29');
	});

	it('returns null when truncated', () => {
		expect(exifTakenDate(withExif(bareJpeg(), D).slice(0, 40))).toBeNull();
	});

	it('survives a corrupt IFD count', () => {
		const bytes = withExif(bareJpeg(), D);
		// IFD0 count sits at T+8 = 2 + 10 + 8 = 20 (little-endian).
		bytes[20] = 0xff;
		bytes[21] = 0xff;
		// Break the ExifIFD pointer tag too, so the capped scan must run off the buffer.
		bytes[22] = 0;
		bytes[23] = 0;
		expect(exifTakenDate(bytes)).toBeNull();
	});
});

describe('readTakenDate', () => {
	it('reads from a Blob', async () => {
		const blob = new Blob([withExif(bareJpeg(), D) as BlobPart]);
		expect(await readTakenDate(blob)).toBe('1998-06-20');
	});
});
