import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import AlsoAskChoice from './AlsoAskChoice.svelte';

const CANDIDATES = [
	{ journalId: 'j-1', name: 'Alan' },
	{ journalId: 'j-2', name: 'Bea' },
	{ journalId: 'j-3', name: 'Cy' }
];

describe('AlsoAskChoice', () => {
	it('renders nothing with no candidates', () => {
		mount(AlsoAskChoice, { candidates: [], selected: [], onchange: vi.fn() });

		expect(screen.queryByTestId('also-ask')).toBeNull();
	});

	it('emits ticked ids in candidate order', async () => {
		const onchange = vi.fn();
		mount(AlsoAskChoice, { candidates: CANDIDATES, selected: ['j-3'], onchange });

		// `j-3` is already selected; ticking `j-1` must still yield candidate order.
		await fireEvent.click(screen.getByTestId('also-ask-j-1'));

		expect(onchange).toHaveBeenLastCalledWith(['j-1', 'j-3']);
	});

	it('unticking removes only that id', async () => {
		const onchange = vi.fn();
		mount(AlsoAskChoice, { candidates: CANDIDATES, selected: ['j-1', 'j-3'], onchange });

		await fireEvent.click(screen.getByTestId('also-ask-j-1'));

		expect(onchange).toHaveBeenLastCalledWith(['j-3']);
	});
});
