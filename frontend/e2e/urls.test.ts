import { describe, expect, it } from 'vitest';
import { isOnOrigin } from './urls';

/**
 * Boundary coverage for `isOnOrigin`, extracted from the bug it replaces:
 * `onboarding-drill.spec.ts` used to assert `url.startsWith(origin)`, which a same-prefix but
 * different-origin URL (a longer port, or a host that merely starts with the drill's host)
 * satisfies without actually being on that origin. See boundary matrix in the module doc and
 * below.
 *
 * | case                          | url                                          | origin                    | expected |
 * |--------------------------------|----------------------------------------------|----------------------------|----------|
 * | exact match, path+query        | http://127.0.0.1:8174/join?token=abc          | http://127.0.0.1:8174      | true     |
 * | exact match, bare origin       | http://127.0.0.1:8174                         | http://127.0.0.1:8174      | true     |
 * | host case folded               | http://127.0.0.1:8174 (host already lowercase)| http://127.0.0.1:8174      | true     |
 * | port-suffix collision          | http://127.0.0.1:81749/join                   | http://127.0.0.1:8174      | false    |
 * | host-suffix collision          | http://127.0.0.1:8174.evil.example/join       | http://127.0.0.1:8174      | false    |
 * | different port                 | http://127.0.0.1:8173/join                    | http://127.0.0.1:8174      | false    |
 * | different host                 | http://localhost:8174/join                    | http://127.0.0.1:8174      | false    |
 * | scheme mismatch                | https://127.0.0.1:8174/join                   | http://127.0.0.1:8174      | false    |
 * | empty string                   | ''                                            | http://127.0.0.1:8174      | false    |
 * | relative path (no scheme/host) | /join?token=abc                               | http://127.0.0.1:8174      | false    |
 * | protocol-relative              | //127.0.0.1:8174/join                         | http://127.0.0.1:8174      | false    |
 * | whitespace only                | '   '                                         | http://127.0.0.1:8174      | false    |
 */
describe('isOnOrigin', () => {
	const drillOrigin = 'http://127.0.0.1:8174';

	it('accepts an absolute URL on the exact origin, with a path and query', () => {
		expect(isOnOrigin('http://127.0.0.1:8174/join?token=abc', drillOrigin)).toBe(true);
	});

	it('accepts the bare origin with no path', () => {
		expect(isOnOrigin('http://127.0.0.1:8174', drillOrigin)).toBe(true);
	});

	it('rejects a port that merely has the origin as a numeric prefix', () => {
		// The bug `startsWith` had: 81749 starts with 8174 as a string, but is a different port.
		expect(isOnOrigin('http://127.0.0.1:81749/join', drillOrigin)).toBe(false);
	});

	it('rejects a host that merely starts with the origin host', () => {
		expect(isOnOrigin('http://127.0.0.1:8174.evil.example/join', drillOrigin)).toBe(false);
	});

	it('rejects a different port on the same host', () => {
		expect(isOnOrigin('http://127.0.0.1:8173/join', drillOrigin)).toBe(false);
	});

	it('rejects a different host on the same port', () => {
		expect(isOnOrigin('http://localhost:8174/join', drillOrigin)).toBe(false);
	});

	it('rejects a scheme mismatch', () => {
		expect(isOnOrigin('https://127.0.0.1:8174/join', drillOrigin)).toBe(false);
	});

	it('rejects an empty string', () => {
		expect(isOnOrigin('', drillOrigin)).toBe(false);
	});

	it('rejects a relative path with no scheme or host', () => {
		expect(isOnOrigin('/join?token=abc', drillOrigin)).toBe(false);
	});

	it('rejects a protocol-relative URL', () => {
		expect(isOnOrigin('//127.0.0.1:8174/join', drillOrigin)).toBe(false);
	});

	it('rejects whitespace-only input', () => {
		expect(isOnOrigin('   ', drillOrigin)).toBe(false);
	});
});
