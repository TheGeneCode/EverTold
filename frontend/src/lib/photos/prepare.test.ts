import { describe, expect, it, vi } from 'vitest';
import { bareJpeg, withExif } from '#lib/photos/exifFixture.ts';
import {
	fitWithin,
	PhotoUnreadableError,
	preparePhoto,
	type DecodedImage,
	type PhotoDeps
} from '#lib/photos/prepare.ts';

function fakeDeps(
	width: number,
	height: number,
	encoded: Blob | null = new Blob(['j'], { type: 'image/jpeg' })
): { deps: PhotoDeps; release: ReturnType<typeof vi.fn>; encode: ReturnType<typeof vi.fn> } {
	const release = vi.fn();
	const encode = vi.fn(async () => encoded);
	const decoded: DecodedImage = { source: {} as CanvasImageSource, width, height, release };
	return { deps: { decode: async () => decoded, encode }, release, encode };
}

const photo = (): Blob => new Blob([withExif(bareJpeg(), '1998:06:20 14:03:00') as BlobPart]);

describe('fitWithin', () => {
	it.each([
		[4000, 3000, 3200, 2400],
		[3000, 4000, 2400, 3200],
		[3200, 10, 3200, 10],
		[800, 600, 800, 600],
		[1, 99999, 1, 3200]
	])('(%i,%i) -> (%i,%i)', (w, h, ew, eh) => {
		expect(fitWithin(w, h)).toEqual({ width: ew, height: eh });
	});
});

describe('preparePhoto', () => {
	it('scales down and keeps the taken date', async () => {
		const { deps, release, encode } = fakeDeps(4000, 3000);
		const out = await preparePhoto(photo(), deps);
		expect(out).toMatchObject({ width: 3200, height: 2400, takenDate: '1998-06-20' });
		expect(encode).toHaveBeenCalledWith(expect.anything(), 3200, 2400);
		expect(release).toHaveBeenCalledTimes(1);
	});

	it('re-encodes small images too', async () => {
		const { deps, encode } = fakeDeps(800, 600);
		await preparePhoto(photo(), deps);
		expect(encode).toHaveBeenCalledWith(expect.anything(), 800, 600);
	});

	it('rejects an undecodable file', async () => {
		const deps: PhotoDeps = {
			decode: async () => {
				throw new Error('nope');
			},
			encode: async () => null
		};
		await expect(preparePhoto(photo(), deps)).rejects.toBeInstanceOf(PhotoUnreadableError);
	});

	it('rejects a null or empty encode and still releases', async () => {
		for (const encoded of [null, new Blob([])]) {
			const { deps, release } = fakeDeps(800, 600, encoded);
			await expect(preparePhoto(photo(), deps)).rejects.toBeInstanceOf(PhotoUnreadableError);
			expect(release).toHaveBeenCalledTimes(1);
		}
	});
});
