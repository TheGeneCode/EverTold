import { beforeEach, describe, expect, it } from 'vitest';
import { rememberClaimIntent, resetClaimIntent, takeClaimIntent } from '#lib/boot/claimIntent.ts';

beforeEach(() => {
	resetClaimIntent();
});

describe('claimIntent', () => {
	it('an intent is spent by the first read', () => {
		rememberClaimIntent('viewer');
		expect(takeClaimIntent()).toBe('feed');
		expect(takeClaimIntent()).toBe(null);
	});

	it('each role maps to its own surface', () => {
		rememberClaimIntent('steward');
		expect(takeClaimIntent()).toBe('admin');

		rememberClaimIntent('journaler');
		expect(takeClaimIntent()).toBe('journal');

		rememberClaimIntent('viewer');
		expect(takeClaimIntent()).toBe('feed');
	});

	it('taking with nothing pending is null', () => {
		resetClaimIntent();
		expect(takeClaimIntent()).toBe(null);
	});

	it('a later intent replaces an unspent one', () => {
		rememberClaimIntent('viewer');
		rememberClaimIntent('journaler');
		expect(takeClaimIntent()).toBe('journal');
	});
});
