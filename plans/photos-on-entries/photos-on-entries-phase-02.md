## Phase Context
Phase 2 of 5. Phase 1 (independent of this one) made the upload path photo-ready. This phase adds
the pure, DOM-light modules the capture UI needs: a JPEG EXIF date reader, the on-device prepare
step (decode → orient → downscale → JPEG, which drops all metadata including GPS), and the
"suggest a memory date" rule. No UI and no network.
Strategy: `plans/photos-on-entries/strategy-photos-on-entries.md` (see "What bytes are stored").
Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan <this file>`,
which resumes from its checkpoint.

# Plan: Photos on entries — photo preparation

## Context
Decided with the user (2026-12-10): Evertold stores a **re-encoded** photo, not the original. The
long edge is ≤ 3200 px, the format is JPEG at quality 0.9, EXIF orientation is applied in the
pixels, and no metadata is kept. That strips GPS, keeps Viewer downloads small, and makes every
photo displayable in every browser. The EXIF "taken" date must be read from the original bytes
*before* re-encoding, because re-encoding throws it away. All of it is client-side because the
server has no image library and must not get one (1 GB container cap).

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Memory date shape | `import type { MemoryDate } from '#lib/journaler/fields.ts'` (`occurred_precision: 'exact'\|'year'\|'range'\|'era'\|'unknown'`, `occurred_start`, `occurred_end`, `era_label`) |
| How an exact date is emitted | `frontend/src/lib/components/MemoryDatePicker.svelte::currentValue` `case 'exact'` → `{occurred_precision:'exact', occurred_start: 'YYYY-MM-DD', occurred_end: null, era_label: null}` |
| Pure-module + co-located test style | `frontend/src/lib/voice/transcript.ts` + `transcript.test.ts`; `frontend/src/lib/voice/recorder.ts` (injected browser seams for testability) |
| Vitest runner | `cd frontend; npm run test` (part of `just check-fast`) |

## Approach
Three small modules under a new `frontend/src/lib/photos/`. `exif.ts` is a bounds-checked
hand-written reader. It walks JPEG segments to the APP1 `Exif` block, then TIFF IFD0 →
ExifIFD (`0x8769`) → `DateTimeOriginal` (`0x9003`). It returns `YYYY-MM-DD` or `null` and
**never throws**: a photo with odd metadata must still be addable. `prepare.ts` puts the browser
calls (`<img>` decode, `<canvas>` encode) behind an injectable `PhotoDeps` seam, as `recorder.ts`
does, so its logic is unit-tested without a DOM. `dateSuggestion.ts` is pure. Rejected: the
`exifr` dependency (CLAUDE.md "self-contained", and only one tag is needed) and
`createImageBitmap({imageOrientation})` (uneven Safari support; `drawImage(<img>)` already
honours orientation in Chrome 81+, Safari 13.1+, Firefox 77+).

## Implementation Steps
**Model profile:** 1 opus · 4 sonnet · 0 haiku

### Step 1 — Test fixture builder
**Model:** sonnet — fully specified byte layout.
New `C:\Users\localuser\dev\evertold\frontend\src\lib\photos\exifFixture.ts` (test/e2e helper only;
nothing in the app imports it). Exports:
```ts
/** Splice an APP1 Exif segment carrying only DateTimeOriginal right after a JPEG's SOI. */
export function withExif(
	jpeg: Uint8Array,
	dateTimeOriginal: string, // 'YYYY:MM:DD HH:MM:SS' (19 chars)
	options?: { littleEndian?: boolean }
): Uint8Array;
/** SOI + (optional segments) + EOI: parseable, not decodable. For exif.ts unit tests. */
export function bareJpeg(): Uint8Array; // [0xFF,0xD8,0xFF,0xD9]
```
Layout `withExif` writes, offsets relative to the TIFF header start (T):
- marker `FF E1`, then u16 BE segment length = 2 + 6 + 64 = **72**, then `"Exif\0\0"`.
- T+0: `II` (`0x49 0x49`) when littleEndian (default true), else `MM`. T+2: u16 42. T+4: u32 8.
- T+8: IFD0: u16 count 1; entry {tag u16 `0x8769`, type u16 4, count u32 1, value u32 **26**}; u32 next 0.
- T+26: ExifIFD: u16 count 1; entry {tag `0x9003`, type 2, count 20, value u32 **44**}; u32 next 0.
- T+44: 19 ASCII bytes of `dateTimeOriginal` + `0x00`.
Every multi-byte TIFF value is written in the chosen byte order. The segment length is always BE.
Throw if `jpeg` does not start `FF D8` or the date is not 19 chars. It is a test helper, so a
loud failure is right.

### Step 2 — EXIF date reader
**Model:** sonnet — specified algorithm, exhaustive test backstop.
New `C:\Users\localuser\dev\evertold\frontend\src\lib\photos\exif.ts`:
```ts
/** How much of a file is read looking for EXIF. APP1 is near the start; 256 KiB is generous. */
export const EXIF_SCAN_BYTES = 256 * 1024;

/** `YYYY-MM-DD` from a JPEG's DateTimeOriginal, or null. Never throws. */
export function exifTakenDate(bytes: ArrayBuffer | Uint8Array): string | null;

/** Reads the head of `file` and calls `exifTakenDate`. Never rejects (returns null). */
export async function readTakenDate(file: Blob): Promise<string | null>;
```
Algorithm (`DataView`, every read guarded by a `need(offset, n)` bounds check that returns null):
1. Require `FF D8`. `offset = 2`.
2. Loop: byte at offset must be `0xFF`, else null. `marker = byte[offset+1]`. `0xDA` (SOS) or
   `0xD9` (EOI) → null. `len = u16BE(offset+2)`, which must be ≥ 2. If `marker === 0xE1` and the six
   bytes at `offset+4` are `Exif\0\0`, parse TIFF at `t = offset+10` and **return its result**
   (null included). Do not keep scanning past an Exif block. Otherwise `offset += 2 + len`.
   Non-Exif APP1 (XMP, `http://ns.adobe.com/…`) is skipped by this rule.
3. TIFF: `II` → little-endian, `MM` → big-endian, else null. u16 at t+2 must be 42.
   `ifd0 = t + u32(t+4)`. `exifIfd = findTag(ifd0, 0x8769)` read as u32 → `t + value`.
   `entry = findTag(exifIfd, 0x9003)`: type must be 2 and count ≥ 19. The value is at
   `t + u32(entry+8)` when count > 4 (always true here). Read 19 ASCII chars.
   `findTag(ifd, tag)`: `n = u16(ifd)`, cap `n` at 512 (corrupt-count guard), scan 12-byte
   entries at `ifd + 2 + 12*i`, and return the entry offset or null.
4. Match `/^(\d{4}):(\d{2}):(\d{2})[ T]/`. Year must be 1826..9999 (the first photograph), month
   1..12, and day 1..days-in-month (leap years via `new Date(Date.UTC(y, m, 0)).getUTCDate()`).
   `0000:00:00` and impossible dates → null. Return `` `${y}-${m}-${d}` ``.
Wrap the whole body in `try { … } catch { return null; }` as the last line of defence, with a
comment that a reader bug must never block adding a photo. `readTakenDate`:
`exifTakenDate(await file.slice(0, EXIF_SCAN_BYTES).arrayBuffer())` inside try/catch → null.

### Step 3 — Memory-date suggestion rule
**Model:** sonnet — pure function.
New `C:\Users\localuser\dev\evertold\frontend\src\lib\photos\dateSuggestion.ts`:
```ts
import type { MemoryDate } from '#lib/journaler/fields.ts';

/**
 * A photo taken this recently is far more likely to be a phone snap of an old print, or a fresh
 * scan, than the moment the memory is about. Its EXIF date is "today", so suggesting it would be
 * wrong more often than right.
 */
export const RECENT_DAYS = 60;

/**
 * The memory date a photo suggests, or null. Only ever a suggestion: the editor asks first.
 * Null when there is no taken date, when the memory is already dated (never second-guess the
 * Journaler), when the date is in the future (a wrong camera clock), before 1900, or within
 * RECENT_DAYS of `now`.
 */
export function suggestMemoryDate(taken: string | null, current: MemoryDate, now: Date): MemoryDate | null;
```
Compare whole days with `Date.UTC(y, m-1, d)` against
`Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())`, using the device's calendar day
as `uploads.ts::localDate` does. Return
`{ occurred_precision: 'exact', occurred_start: taken, occurred_end: null, era_label: null }`.
"Already dated" means `current.occurred_precision !== 'unknown'`.

### Step 4 — Prepare a photo on the device
**Model:** opus — browser image pipeline with silent-failure traps (orientation, alpha, canvas memory on iOS, leaked object URLs).
New `C:\Users\localuser\dev\evertold\frontend\src\lib\photos\prepare.ts`. Self-contained spec:
```ts
import { readTakenDate } from '#lib/photos/exif.ts';

/** Long edge after preparation. 3200 px = 10.7 in at 300 dpi, enough for a printed book. */
export const MAX_EDGE_PX = 3200;
export const JPEG_QUALITY = 0.9;

/** The browser could not open the file as a picture (e.g. HEIC on Chrome). Kind copy in the UI. */
export class PhotoUnreadableError extends Error {}

export interface PreparedPhoto {
	blob: Blob;          // always image/jpeg, no metadata
	width: number;       // of `blob`, after orientation and scaling
	height: number;
	takenDate: string | null; // from the ORIGINAL bytes, YYYY-MM-DD
}

export interface DecodedImage {
	source: CanvasImageSource;
	width: number;  // naturalWidth: already orientation-corrected by the browser
	height: number;
	release(): void; // revoke object URL etc. Must be safe to call twice.
}

export interface PhotoDeps {
	decode(file: Blob): Promise<DecodedImage>;               // rejects if undecodable
	encode(source: CanvasImageSource, width: number, height: number): Promise<Blob | null>;
}

/** Scale (w,h) so the long edge is ≤ maxEdge. Never upscales; rounds; each side ≥ 1. */
export function fitWithin(width: number, height: number, maxEdge?: number): { width: number; height: number };

export const browserPhotoDeps: PhotoDeps;

export async function preparePhoto(file: Blob, deps?: PhotoDeps): Promise<PreparedPhoto>;
```
Behaviour, all required:
- `preparePhoto`: `takenDate = await readTakenDate(file)` **first** (it never rejects). Then
  `decoded = await deps.decode(file)`, where any rejection becomes `PhotoUnreadableError` with the
  cause attached. `width`/`height` of 0 also become `PhotoUnreadableError`.
  `{width,height} = fitWithin(decoded.width, decoded.height)`. `blob = await deps.encode(...)`.
  `null`, or a blob with size 0, becomes `PhotoUnreadableError`. `decoded.release()` runs in a
  `finally`, so it is called on every path after a successful decode.
- **Always re-encode**, even when the image is already ≤ 3200 px and JPEG. Re-encoding is what
  strips GPS. Say so in a comment.
- `browserPhotoDeps.decode`: `url = URL.createObjectURL(file)`; `img = new Image()`;
  `img.decoding = 'async'`; `img.src = url`; `await img.decode()`. Return `naturalWidth`/`naturalHeight`.
  `release` revokes `url` once (guard flag). On decode rejection, revoke before rethrowing.
  Comment: an `<img>`'s natural size and its `drawImage` output are already EXIF-oriented, because
  CSS `image-orientation: from-image` is the default. Do not rotate by hand, or iPhone portraits
  end up rotated twice.
- `browserPhotoDeps.encode`: `canvas = document.createElement('canvas')` with the target size.
  `ctx = canvas.getContext('2d')` (null → resolve null). Fill `#ffffff` first, because JPEG has no
  alpha and a transparent PNG would otherwise turn black. Set `ctx.imageSmoothingQuality = 'high'`,
  then `drawImage(source, 0, 0, width, height)`. Wrap
  `canvas.toBlob(resolve, 'image/jpeg', JPEG_QUALITY)` in a Promise. In a `finally`, set
  `canvas.width = canvas.height = 0`. Comment: iOS Safari keeps canvas memory until the canvas is
  shrunk, and several photos in a row would otherwise exhaust its per-page canvas budget.
  3200×3200 = 10.2 MP stays under iOS's 16.7 MP canvas-area ceiling.
- Default `deps` parameter is `browserPhotoDeps`.
- Do not read `file.type` to pre-reject. Whether the browser can decode it is the only test that
  matters (some Android galleries hand over `''`).

### Step 5 — Unit tests
**Model:** sonnet — from the Tests table below.
New `frontend/src/lib/photos/exif.test.ts`, `dateSuggestion.test.ts`, `prepare.test.ts`. The
prepare tests inject fake `PhotoDeps`, with no DOM. The DOM-backed `browserPhotoDeps` is covered
by phase 4's e2e spec in a real browser.

## Tests
| Test name | Setup | Expected |
|---|---|---|
| exif: reads little-endian | `withExif(bareJpeg(), '1998:06:20 14:03:00')` | `'1998-06-20'` |
| exif: reads big-endian | same, `{littleEndian:false}` | `'1998-06-20'` |
| exif: skips a non-Exif APP1 first | splice an `FF E1` XMP segment before the Exif one | `'1998-06-20'` |
| exif: no EXIF | `bareJpeg()` | `null` |
| exif: not a JPEG | PNG signature bytes; empty buffer | `null`, no throw |
| exif: zero date | `'0000:00:00 00:00:00'` | `null` |
| exif: impossible date | `'2001:02:29 10:00:00'`, `'1999:13:01 …'` | `null` |
| exif: leap day | `'2000:02:29 10:00:00'` | `'2000-02-29'` |
| exif: truncated | `withExif(...)` sliced to 40 bytes | `null`, no throw |
| exif: corrupt IFD count | patch IFD0 count to 0xFFFF | `null`, no throw |
| readTakenDate on Blob | `new Blob([withExif(...)])` | `'1998-06-20'` |
| suggest: undated + old photo | taken `'1998-06-20'`, `UNDATED`, now 2026-12-10 | exact 1998-06-20 |
| suggest: already dated | current precision `'year'` | `null` |
| suggest: recent (59 days) vs (61 days) | taken = now − 59 d / now − 61 d | `null` / suggestion |
| suggest: future, pre-1900, null | — | `null` ×3 |
| fitWithin cells | (4000,3000) (3000,4000) (3200,10) (800,600) (1,99999) | (3200,2400) (2400,3200) (3200,10) (800,600) (1,3200) |
| prepare: scales and keeps date | fake decode 4000×3000, fake encode returns `Blob(['j'],{type:'image/jpeg'})`; input `withExif` blob | `{width:3200,height:2400,takenDate:'1998-06-20'}`; encode called with 3200,2400; `release` called once |
| prepare: re-encodes small images too | decode 800×600 | encode called with 800,600 |
| prepare: undecodable | decode rejects | rejects `PhotoUnreadableError` |
| prepare: encode null / empty | encode resolves `null`, then a 0-byte blob | `PhotoUnreadableError`; `release` still called |

## Verification
```powershell
just check-fast
```
No smoke step: nothing here is reachable from the UI until phase 3.
