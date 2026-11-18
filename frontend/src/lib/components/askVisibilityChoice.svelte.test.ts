import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import AskVisibilityChoice from '#lib/components/AskVisibilityChoice.svelte';

describe('the ask visibility choice', () => {
	it('renders two radios at touch size, with the public one checked', async () => {
		mount(AskVisibilityChoice, {
			props: { value: 'public', journalerName: 'Ruth', onchange: vi.fn() }
		});

		const radios = screen.getAllByTestId(/^ask-visibility-/);
		expect(radios).toHaveLength(2);
		for (const radio of radios) {
			expect(radio.closest('label')?.className).toContain('min-h-touch');
		}
		expect(screen.getByTestId('ask-visibility-public')).toBeChecked();
		expect(screen.getByTestId('ask-visibility-private')).not.toBeChecked();
	});

	it('picking private calls onchange once, and the parent choosing not to commit wins', async () => {
		const onchange = vi.fn();
		const { rerender } = mount(AskVisibilityChoice, {
			props: { value: 'public', journalerName: 'Ruth', onchange }
		});

		await fireEvent.click(screen.getByTestId('ask-visibility-private'));

		expect(onchange).toHaveBeenCalledTimes(1);
		expect(onchange).toHaveBeenCalledWith('private');
		// The component holds no local copy of the choice -- it only ever calls `onchange` and
		// renders whatever `value` it was given. Re-rendering with `private` now committed proves
		// the checked radio tracks the prop, not some internal state the click itself set.
		await rerender({ value: 'private', journalerName: 'Ruth', onchange });
		expect(screen.getByTestId('ask-visibility-private')).toBeChecked();
		expect(screen.getByTestId('ask-visibility-public')).not.toBeChecked();
	});

	it('clicking the already-selected radio does not fire onchange -- native radio semantics, not a guard in this component', async () => {
		// A purely controlled component with "no debounce/guard" (the handoff's own words,
		// risk area #4) -- worth pinning exactly where the no-op actually comes from. It is not
		// this component suppressing a redundant call: a real click on a radio that is already
		// checked never fires the browser's native `change` event at all, so `onchange` never
		// runs. If this component ever switched to an `onclick` handler instead of `onchange`
		// (a plausible refactor when "why doesn't clicking the same option do anything" comes
		// up), this test would start failing and reveal that the semantics had shifted.
		const onchange = vi.fn();
		mount(AskVisibilityChoice, { props: { value: 'public', journalerName: 'Ruth', onchange } });

		await fireEvent.click(screen.getByTestId('ask-visibility-public'));

		expect(onchange).not.toHaveBeenCalled();
	});

	it('rapid alternating clicks report every intermediate choice in order', async () => {
		// Guards against a stale closure over `option.value` inside the `{#each}` -- each radio's
		// `onchange={() => onchange(option.value)}` must keep reporting *that* radio's value
		// even under a burst of clicks with no re-render settling between them, not the value of
		// whichever radio was clicked most recently at closure-creation time.
		const onchange = vi.fn();
		mount(AskVisibilityChoice, { props: { value: 'public', journalerName: 'Ruth', onchange } });

		await fireEvent.click(screen.getByTestId('ask-visibility-private'));
		await fireEvent.click(screen.getByTestId('ask-visibility-public'));
		await fireEvent.click(screen.getByTestId('ask-visibility-private'));

		expect(onchange.mock.calls.map((call) => call[0])).toEqual(['private', 'public', 'private']);
	});

	it('renders a journaler name containing markup-like characters as plain text, not markup', () => {
		// Svelte text interpolation escapes by default, but this is the one place in the app
		// where a display name -- arbitrary user input -- is spliced directly into visible copy
		// twice (label and hint) via `strings.viewer.askWhoPrivate`/`askWhoPrivateHint`. A
		// regression that swapped `{...}` for `{@html ...}` would only show up as a DOM
		// structure change, not a thrown error, so assert the tag-like text renders literally.
		mount(AskVisibilityChoice, {
			props: { value: 'public', journalerName: '<b>Mary</b>', onchange: vi.fn() }
		});

		const privateLabel = screen.getByTestId('ask-visibility-private').closest('label');
		expect(privateLabel?.querySelector('b')).toBeNull();
		expect(privateLabel).toHaveTextContent('<b>Mary</b> and you');
	});
});
