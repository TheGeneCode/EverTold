/**
 * Whether `url` is an absolute URL on exactly `origin` — scheme, host, and port must all match.
 *
 * Not `url.startsWith(origin)`: a prefix check also accepts a URL that merely begins with the
 * same characters, e.g. `http://127.0.0.1:81749/x` (port collision) or
 * `http://127.0.0.1:8174.evil.example/x` (host collision) both start with
 * `http://127.0.0.1:8174` without being on it. `onboarding-drill.spec.ts` uses this to prove a
 * minted claim link points at *this* drill's own server, not merely resembles it — the same
 * reasoning `conflict.ts` already applies via `new URL(...).origin`.
 *
 * A relative or otherwise unparsable `url` returns `false` rather than throwing: `new URL` on a
 * non-absolute string throws, and "not an absolute URL on this origin" is exactly what a caller
 * asking this question wants for that case.
 */
export function isOnOrigin(url: string, origin: string): boolean {
	try {
		return new URL(url).origin === origin;
	} catch {
		return false;
	}
}
