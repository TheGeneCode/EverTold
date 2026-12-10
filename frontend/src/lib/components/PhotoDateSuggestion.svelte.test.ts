import { render as mount, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import PhotoDateSuggestion from '#lib/components/PhotoDateSuggestion.svelte';

describe('PhotoDateSuggestion', () => {
	let savedTz: string | undefined;
	beforeEach(() => {
		savedTz = process.env.TZ;
		process.env.TZ = 'America/Chicago';
	});
	afterEach(() => {
		if (savedTz === undefined) delete process.env.TZ;
		else process.env.TZ = savedTz;
	});

	it('names the chosen day, not the day before, west of UTC', () => {
		mount(PhotoDateSuggestion, {
			props: {
				suggestion: {
					occurred_precision: 'exact',
					occurred_start: '1998-06-20',
					occurred_end: null,
					era_label: null
				},
				onaccept: () => {},
				ondismiss: () => {}
			}
		});
		const expected = new Date(1998, 5, 20).toLocaleDateString(undefined, { dateStyle: 'long' });
		expect(screen.getByTestId('photo-date-suggestion')).toHaveTextContent(expected);
	});
});
