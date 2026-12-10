/**
 * Prepare a photo on the device before it is queued: read its taken date from the original bytes,
 * then decode -> (browser-applied) orient -> downscale -> re-encode as JPEG. The re-encode drops
 * every byte of metadata, GPS included, and makes the stored photo displayable in every browser.
 *
 * The browser calls (`<img>` decode, `<canvas>` encode) sit behind the injectable `PhotoDeps`
 * seam, as `recorder.ts` does, so the logic here is unit-tested without a DOM.
 */

import { readTakenDate } from '#lib/photos/exif.ts';

/** Long edge after preparation. 3200 px = 10.7 in at 300 dpi, enough for a printed book. */
export const MAX_EDGE_PX = 3200;
export const JPEG_QUALITY = 0.9;

/** The browser could not open the file as a picture (e.g. HEIC on Chrome). Kind copy in the UI. */
export class PhotoUnreadableError extends Error {
	constructor(message = 'This picture could not be opened.', options?: ErrorOptions) {
		super(message, options);
		this.name = 'PhotoUnreadableError';
	}
}

export interface PreparedPhoto {
	/** Always image/jpeg, no metadata. */
	blob: Blob;
	/** Of `blob`, after orientation and scaling. */
	width: number;
	height: number;
	/** From the ORIGINAL bytes, YYYY-MM-DD. */
	takenDate: string | null;
}

export interface DecodedImage {
	source: CanvasImageSource;
	/** naturalWidth: already orientation-corrected by the browser. */
	width: number;
	height: number;
	/** Revoke object URL etc. Must be safe to call twice. */
	release(): void;
}

export interface PhotoDeps {
	/** Rejects if undecodable. */
	decode(file: Blob): Promise<DecodedImage>;
	encode(source: CanvasImageSource, width: number, height: number): Promise<Blob | null>;
}

/** Scale (w,h) so the long edge is <= maxEdge. Never upscales; rounds; each side >= 1. */
export function fitWithin(
	width: number,
	height: number,
	maxEdge: number = MAX_EDGE_PX
): { width: number; height: number } {
	const scale = Math.min(1, maxEdge / Math.max(width, height));
	return {
		width: Math.max(1, Math.round(width * scale)),
		height: Math.max(1, Math.round(height * scale))
	};
}

export const browserPhotoDeps: PhotoDeps = {
	async decode(file) {
		// An `<img>`'s natural size and its `drawImage` output are already EXIF-oriented, because
		// CSS `image-orientation: from-image` is the default. Do not rotate by hand, or iPhone
		// portraits end up rotated twice.
		const url = URL.createObjectURL(file);
		let revoked = false;
		const release = (): void => {
			if (revoked) return;
			revoked = true;
			URL.revokeObjectURL(url);
		};
		const img = new Image();
		img.decoding = 'async';
		img.src = url;
		try {
			await img.decode();
		} catch (error) {
			release();
			throw error;
		}
		return { source: img, width: img.naturalWidth, height: img.naturalHeight, release };
	},

	async encode(source, width, height) {
		const canvas = document.createElement('canvas');
		canvas.width = width;
		canvas.height = height;
		try {
			const ctx = canvas.getContext('2d');
			if (ctx === null) return null;
			// JPEG has no alpha: without a white backdrop a transparent PNG would turn black.
			ctx.fillStyle = '#ffffff';
			ctx.fillRect(0, 0, width, height);
			ctx.imageSmoothingQuality = 'high';
			ctx.drawImage(source, 0, 0, width, height);
			return await new Promise<Blob | null>((resolve) => {
				canvas.toBlob(resolve, 'image/jpeg', JPEG_QUALITY);
			});
		} finally {
			// iOS Safari keeps canvas memory until the canvas is shrunk, and several photos in a row
			// would otherwise exhaust its per-page canvas budget. 3200x3200 = 10.2 MP stays under
			// iOS's 16.7 MP canvas-area ceiling.
			canvas.width = 0;
			canvas.height = 0;
		}
	}
};

export async function preparePhoto(
	file: Blob,
	deps: PhotoDeps = browserPhotoDeps
): Promise<PreparedPhoto> {
	// First, from the original bytes: re-encoding below throws the EXIF date away. Never rejects.
	const takenDate = await readTakenDate(file);

	// No `file.type` pre-check: whether the browser can decode it is the only test that matters
	// (some Android galleries hand over an empty type).
	let decoded: DecodedImage;
	try {
		decoded = await deps.decode(file);
	} catch (error) {
		throw new PhotoUnreadableError(undefined, { cause: error });
	}

	try {
		if (!(decoded.width > 0) || !(decoded.height > 0)) throw new PhotoUnreadableError();
		const { width, height } = fitWithin(decoded.width, decoded.height);
		// Always re-encode, even when the photo is already a small enough JPEG: re-encoding is what
		// strips GPS and every other piece of metadata.
		const blob = await deps.encode(decoded.source, width, height);
		if (blob === null || blob.size === 0) throw new PhotoUnreadableError();
		return { blob, width, height, takenDate };
	} finally {
		decoded.release();
	}
}
