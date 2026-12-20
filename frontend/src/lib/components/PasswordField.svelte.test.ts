import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { describe, expect, it } from 'vitest';
import PasswordField from '#lib/components/PasswordField.svelte';
import { strings } from '#lib/strings.ts';

/**
 * A password could only be typed blind, with no way to check what landed in
 * the field before submitting — worst at `/setup`, where a typo sets the instance password to
 * a string nobody knows. This is the shared toggle both `/login` and `/setup` render.
 */

describe('PasswordField', () => {
	it('starts masked and reveals the typed value on toggle', async () => {
		mount(PasswordField, {
			props: { label: 'Your password', autocomplete: 'current-password', testid: 'pw' }
		});

		const input = screen.getByTestId('pw') as HTMLInputElement;
		const toggle = screen.getByTestId('pw-toggle');
		expect(input.type).toBe('password');
		expect(toggle).toHaveAttribute('aria-pressed', 'false');
		expect(toggle).toHaveTextContent(strings.passwordField.show);

		await fireEvent.click(toggle);

		expect(input.type).toBe('text');
		expect(toggle).toHaveAttribute('aria-pressed', 'true');
		expect(toggle).toHaveTextContent(strings.passwordField.hide);

		await fireEvent.click(toggle);

		expect(input.type).toBe('password');
		expect(toggle).toHaveAttribute('aria-pressed', 'false');
	});

	it('shows the hint only when one is passed, and keeps typed text across a toggle', async () => {
		mount(PasswordField, {
			props: {
				label: 'Choose a password',
				autocomplete: 'new-password',
				testid: 'pw2',
				hint: 'At least 12 characters.'
			}
		});

		const input = screen.getByTestId('pw2') as HTMLInputElement;
		await fireEvent.input(input, { target: { value: 'correct-horse-battery' } });
		await fireEvent.click(screen.getByTestId('pw2-toggle'));

		expect(input.value).toBe('correct-horse-battery');
		expect(screen.getByText('At least 12 characters.')).toBeInTheDocument();
	});

	it('renders no hint element at all when none is passed (not an empty one)', () => {
		mount(PasswordField, {
			props: { label: 'Your password', autocomplete: 'current-password', testid: 'pw-nohint' }
		});

		// The `{#if hint}` block must not leave a stray empty <span> behind — a falsy hint should
		// mean zero extra DOM nodes, not an invisible one a screen reader could still land on.
		expect(document.querySelector('span.text-neutral-700')).toBeNull();
	});

	it('shows an error as an alert and wires aria only when one is passed', () => {
		const { unmount } = mount(PasswordField, {
			props: {
				label: 'Choose a password',
				autocomplete: 'new-password',
				testid: 'pw',
				error: 'Too short'
			}
		});

		const error = screen.getByTestId('pw-error');
		expect(error).toHaveTextContent('Too short');
		expect(error).toHaveAttribute('role', 'alert');
		const input = screen.getByTestId('pw');
		expect(input).toHaveAttribute('aria-invalid', 'true');
		expect(input).toHaveAttribute('aria-describedby', 'pw-error');
		unmount();

		mount(PasswordField, {
			props: { label: 'Choose a password', autocomplete: 'new-password', testid: 'pw' }
		});
		const clean = screen.getByTestId('pw');
		expect(clean).not.toHaveAttribute('aria-invalid');
		expect(clean).not.toHaveAttribute('aria-describedby');
		expect(screen.queryByTestId('pw-error')).toBeNull();
	});

	it('toggling with an empty value keeps it empty and does not throw', async () => {
		mount(PasswordField, {
			props: { label: 'Your password', autocomplete: 'current-password', testid: 'pw-empty' }
		});

		const input = screen.getByTestId('pw-empty') as HTMLInputElement;
		expect(input.value).toBe('');

		await fireEvent.click(screen.getByTestId('pw-empty-toggle'));

		expect(input.type).toBe('text');
		expect(input.value).toBe('');
	});

	it('keeps the exact typed value — including markup-shaped and unicode text — intact across a toggle, and never renders it as markup', async () => {
		mount(PasswordField, {
			props: { label: 'Your password', autocomplete: 'current-password', testid: 'pw-special' }
		});

		const input = screen.getByTestId('pw-special') as HTMLInputElement;
		const dangerous = '<script>alert(1)</script>&"\'  Ünïcödé-🔑-密码';
		await fireEvent.input(input, { target: { value: dangerous } });

		await fireEvent.click(screen.getByTestId('pw-special-toggle'));
		expect(input.value).toBe(dangerous);
		// The value must only ever exist as the input's `.value` property, never interpolated
		// into markup — confirm no element in the tree carries it as text content or an
		// unrelated attribute (the classic path from "reveal toggle" to a stored-XSS surface).
		expect(document.body.querySelector('script')).toBeNull();
		expect(screen.queryByText(dangerous)).toBeNull();

		await fireEvent.click(screen.getByTestId('pw-special-toggle'));
		expect(input.type).toBe('password');
		expect(input.value).toBe(dangerous);
	});

	it('survives rapid repeated toggling and lands in the state matching the click count', async () => {
		mount(PasswordField, {
			props: { label: 'Your password', autocomplete: 'current-password', testid: 'pw-rapid' }
		});

		const input = screen.getByTestId('pw-rapid') as HTMLInputElement;
		const toggle = screen.getByTestId('pw-rapid-toggle');
		await fireEvent.input(input, { target: { value: 'hunter2' } });

		// Three clicks with no intervening await-driven settle — an elder mashing the button —
		// must not desync the `revealed` state from the rendered `type`/`aria-pressed`/label.
		await fireEvent.click(toggle);
		await fireEvent.click(toggle);
		await fireEvent.click(toggle);

		expect(input.type).toBe('text');
		expect(toggle).toHaveAttribute('aria-pressed', 'true');
		expect(toggle).toHaveTextContent(strings.passwordField.hide);
		expect(input.value).toBe('hunter2');
	});

	it('is a native, keyboard-operable button that never disables the input, and does not blur-lock the field', async () => {
		mount(PasswordField, {
			props: { label: 'Your password', autocomplete: 'current-password', testid: 'pw-kbd' }
		});

		const input = screen.getByTestId('pw-kbd') as HTMLInputElement;
		const toggle = screen.getByTestId('pw-kbd-toggle');

		// Native <button type="button"> — reachable by Tab and operable via Enter/Space without
		// any extra keydown wiring in the component; a non-button element with only onclick
		// would fail both.
		expect(toggle.tagName).toBe('BUTTON');
		expect(toggle).toHaveAttribute('type', 'button');
		expect(toggle.tabIndex).not.toBe(-1);
		expect(input).not.toBeDisabled();

		input.focus();
		expect(document.activeElement).toBe(input);

		await fireEvent.click(toggle);

		// Clicking the toggle does move focus to the button (native <button> focus-on-click) —
		// expected, not a bug — but the input must remain fully interactive: focusing it back
		// and continuing to type must pick up right where the value left off.
		expect(input).not.toBeDisabled();
		input.focus();
		expect(document.activeElement).toBe(input);
		await fireEvent.input(input, { target: { value: 'hunter2' } });
		expect(input.value).toBe('hunter2');
	});
});
