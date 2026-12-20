import { tick } from 'svelte';
import { strings } from '#lib/strings.ts';

/**
 * Mirrors `backend/src/evertold/auth/passwords.py::MIN_PASSWORD_LENGTH`. Counted in code points
 * (`[...value].length`), as Pydantic's `min_length` counts them, so a password this accepts is
 * never refused by the server for length.
 */
export const MIN_PASSWORD_LENGTH = 12;

/** One message per field name; a missing key means the field is fine. */
export type FieldErrors<K extends string> = Partial<Record<K, string>>;

/** `message` when `value` is empty or only whitespace. For names and codes, not passwords. */
export function blankError(value: string, message: string): string | undefined {
	return value.trim() === '' ? message : undefined;
}

/** For a password being typed to sign in: only "is anything there". Spaces count. */
export function currentPasswordError(value: string): string | undefined {
	return value === '' ? strings.formErrors.passwordMissing : undefined;
}

/** For a password being chosen: present, and at least `MIN_PASSWORD_LENGTH` code points. */
export function newPasswordError(value: string): string | undefined {
	const length = [...value].length;
	if (length === 0) return strings.formErrors.newPasswordMissing;
	if (length < MIN_PASSWORD_LENGTH)
		return strings.formErrors.passwordTooShort(length, MIN_PASSWORD_LENGTH);
	return undefined;
}

export function hasErrors(errors: FieldErrors<string>): boolean {
	return Object.values(errors).some((message) => message !== undefined);
}

/** After the errors render, put the cursor in the first field that needs attention. */
export async function focusFirstInvalid(form: HTMLFormElement): Promise<void> {
	await tick();
	form.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
}
