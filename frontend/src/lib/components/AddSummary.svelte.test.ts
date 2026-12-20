import { render as mount, screen } from '@testing-library/svelte';
import { describe, expect, it } from 'vitest';
import AddSummary from '#lib/components/AddSummary.svelte';

/** Shared "add" disclosure summary used by the admin screens. */

function mountInDetails(): HTMLElement {
	// A <summary> only makes sense inside <details>; mount into one.
	const details = document.createElement('details');
	document.body.append(details);
	mount(AddSummary, {
		target: details,
		props: { testid: 'add-x', label: 'Add someone' }
	});
	return screen.getByTestId('add-x');
}

describe('AddSummary', () => {
	it('renders the label and testid on a summary element', () => {
		const summary = mountInDetails();
		expect(summary.tagName).toBe('SUMMARY');
		expect(summary).toHaveTextContent('Add someone');
	});

	it('hides the icon badge from assistive tech', () => {
		const summary = mountInDetails();
		expect(summary.querySelector('span')).toHaveAttribute('aria-hidden', 'true');
		expect(summary.textContent?.trim()).toBe('Add someone');
	});

	it('keeps the large touch target', () => {
		expect(mountInDetails()).toHaveClass('min-h-touch');
	});
});
