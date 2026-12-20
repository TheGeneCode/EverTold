import { describe, expect, it } from 'vitest';
import {
	MIN_PASSWORD_LENGTH,
	blankError,
	currentPasswordError,
	hasErrors,
	newPasswordError
} from '#lib/forms/validation.ts';
import { strings } from '#lib/strings.ts';

describe('newPasswordError', () => {
	it('names empty, short and acceptable passwords', () => {
		expect(newPasswordError('')).toBe(strings.formErrors.newPasswordMissing);
		expect(newPasswordError('a'.repeat(11))).toBe(strings.formErrors.passwordTooShort(11, 12));
		expect(newPasswordError('a'.repeat(MIN_PASSWORD_LENGTH))).toBeUndefined();
	});

	it('counts code points, not UTF-16 units', () => {
		expect(newPasswordError('😀'.repeat(11))).toBe(strings.formErrors.passwordTooShort(11, 12));
		expect(newPasswordError('😀'.repeat(12))).toBeUndefined();
	});
});

describe('blankError', () => {
	it('flags whitespace-only and empty, passes text', () => {
		expect(blankError('   ', 'msg')).toBe('msg');
		expect(blankError('', 'msg')).toBe('msg');
		expect(blankError(' Sam ', 'msg')).toBeUndefined();
	});
});

describe('currentPasswordError', () => {
	it('only rejects empty; a space counts', () => {
		expect(currentPasswordError('')).toBe(strings.formErrors.passwordMissing);
		expect(currentPasswordError(' ')).toBeUndefined();
	});
});

describe('hasErrors', () => {
	it('is true only when a message is present', () => {
		expect(hasErrors({})).toBe(false);
		expect(hasErrors({ a: undefined })).toBe(false);
		expect(hasErrors({ a: 'x' })).toBe(true);
	});
});
