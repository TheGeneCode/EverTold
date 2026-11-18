import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import VariableHelper from '#lib/components/VariableHelper.svelte';
import { buildContext } from '#lib/prompts/facts.ts';
import { member, self } from '#lib/prompts/test-helpers.ts';
import { strings } from '#lib/strings.ts';

const NO_COLLECTIONS = buildContext([self('Marjorie', 1942)]);
const WITH_SIBLING = buildContext([
	self('Marjorie', 1942),
	member('fact-alan', 'Alan', 'sibling', 1938)
]);

describe('which chips are offered', () => {
	it('variable helper hides collection chips for empty groups', () => {
		mount(VariableHelper, { props: { onInsert: vi.fn(), context: NO_COLLECTIONS } });

		// Hidden, not disabled: a button that can only produce an error is the trap
		// UX-PRINCIPLES §7 warns about.
		expect(screen.queryByText(strings.prompts.variableEachChild)).toBeNull();
		expect(screen.queryByText(strings.prompts.variableEachSibling)).toBeNull();
		expect(screen.getByTestId('variable-helper-missing')).toHaveTextContent(
			strings.prompts.relationLabels['sibling'] ?? ''
		);
	});

	it('offers the collection chip once the journal has somebody in that group', () => {
		mount(VariableHelper, { props: { onInsert: vi.fn(), context: WITH_SIBLING } });

		expect(screen.getByText(strings.prompts.variableEachSibling)).toBeInTheDocument();
		expect(screen.queryByText(strings.prompts.variableEachChild)).toBeNull();
	});

	it('names every missing group together, joined, when more than one is empty', () => {
		mount(VariableHelper, { props: { onInsert: vi.fn(), context: NO_COLLECTIONS } });

		// COLLECTION_CHIPS lists child before sibling, and both are empty on NO_COLLECTIONS, so
		// joinLabels must produce the two-item "a and b" join, in that order -- not just contain
		// one of the names as a substring.
		expect(screen.getByTestId('variable-helper-missing')).toHaveTextContent(
			strings.prompts.variableHelperMissing(
				`${strings.prompts.relationLabels['child']} and ${strings.prompts.relationLabels['sibling']}`
			)
		);
	});

	it('drops the missing-group line entirely once nothing is missing', () => {
		const everything = buildContext([
			self('Marjorie', 1942),
			member('fact-alan', 'Alan', 'sibling', 1938),
			member('fact-kim', 'Kim', 'child', 1968)
		]);

		mount(VariableHelper, { props: { onInsert: vi.fn(), context: everything } });

		expect(screen.queryByTestId('variable-helper-missing')).toBeNull();
	});

	it('always offers the scalar chips, whatever the journal knows', () => {
		mount(VariableHelper, { props: { onInsert: vi.fn(), context: NO_COLLECTIONS } });

		for (const label of [
			strings.prompts.variableHometown,
			strings.prompts.variableSpouse,
			strings.prompts.variableAgeIn,
			strings.prompts.variableYearWhenAge
		]) {
			expect(screen.getByText(label)).toBeInTheDocument();
		}
	});

	// The one person who will ever read the finished question is the person it names, so a chip
	// that substitutes the reader's own name ("What was Margaret's first job?" handed to Margaret)
	// is never offered, even though the {name} token itself keeps working for hand-typed or
	// already-written templates (see strings.prompts.variableNames.name).
	it("never offers a chip for the reader's own name", () => {
		mount(VariableHelper, { props: { onInsert: vi.fn(), context: NO_COLLECTIONS } });

		expect(screen.queryByText('their name')).toBeNull();
	});
});

describe('voice', () => {
	it('defaults to third-person copy, for the Steward writing about someone else', () => {
		mount(VariableHelper, { props: { onInsert: vi.fn(), context: NO_COLLECTIONS } });

		expect(screen.getByText(strings.prompts.variableHelperTitle)).toBeInTheDocument();
		expect(screen.getByText(strings.prompts.variableHometown)).toBeInTheDocument();
		expect(screen.getByText(strings.prompts.variableSpouse)).toBeInTheDocument();
	});

	it('switches to first-person copy when voice is self, for the elder writing about themselves', () => {
		mount(VariableHelper, {
			props: { onInsert: vi.fn(), context: NO_COLLECTIONS, voice: 'self' }
		});

		expect(screen.getByText(strings.prompts.variableHelperTitleSelf)).toBeInTheDocument();
		expect(screen.getByText(strings.prompts.variableHometownSelf)).toBeInTheDocument();
		expect(screen.getByText(strings.prompts.variableSpouseSelf)).toBeInTheDocument();
		expect(screen.getByText(strings.prompts.variableAgeInSelf)).toBeInTheDocument();
		expect(screen.getByText(strings.prompts.variableYearWhenAgeSelf)).toBeInTheDocument();

		expect(screen.queryByText(strings.prompts.variableHelperTitle)).toBeNull();
		expect(screen.queryByText(strings.prompts.variableHometown)).toBeNull();
	});

	it('names first-person collection chips when voice is self', () => {
		mount(VariableHelper, {
			props: { onInsert: vi.fn(), context: WITH_SIBLING, voice: 'self' }
		});

		expect(screen.getByText(strings.prompts.variableEachSiblingSelf)).toBeInTheDocument();
		expect(screen.queryByText(strings.prompts.variableEachSibling)).toBeNull();
	});

	it('relabels every chip when voice flips after mount, not just at first render', async () => {
		// SCALAR_CHIPS/COLLECTION_CHIPS became `$derived` specifically so a `voice` prop change
		// reaches the rendered labels -- this proves that actually holds rather than the arrays
		// having been computed once from the mount-time prop value.
		const { rerender } = mount(VariableHelper, {
			props: { onInsert: vi.fn(), context: WITH_SIBLING, voice: 'other' }
		});

		expect(screen.getByText(strings.prompts.variableHelperTitle)).toBeInTheDocument();
		expect(screen.getByText(strings.prompts.variableEachSibling)).toBeInTheDocument();

		await rerender({ onInsert: vi.fn(), context: WITH_SIBLING, voice: 'self' });

		expect(screen.getByText(strings.prompts.variableHelperTitleSelf)).toBeInTheDocument();
		expect(screen.getByText(strings.prompts.variableEachSiblingSelf)).toBeInTheDocument();
		expect(screen.queryByText(strings.prompts.variableHelperTitle)).toBeNull();
		expect(screen.queryByText(strings.prompts.variableEachSibling)).toBeNull();
	});

	it('recomputes which collection chips are offered when context changes after mount', async () => {
		// Same reactivity concern, the other input: `available`/`emptyGroups` derive from
		// `context`, not just `voice`. A journal that starts with nobody down as a sibling and
		// gains one (e.g. a life fact confirmed mid-session) must show the chip without a remount.
		const { rerender } = mount(VariableHelper, {
			props: { onInsert: vi.fn(), context: NO_COLLECTIONS, voice: 'self' }
		});

		expect(screen.queryByText(strings.prompts.variableEachSiblingSelf)).toBeNull();
		expect(screen.getByTestId('variable-helper-missing')).toBeInTheDocument();

		await rerender({ onInsert: vi.fn(), context: WITH_SIBLING, voice: 'self' });

		// WITH_SIBLING still has nobody down as a child, so the missing-group line stays --
		// narrowed to just that one group now that sibling is filled in.
		expect(screen.getByText(strings.prompts.variableEachSiblingSelf)).toBeInTheDocument();
		expect(screen.getByTestId('variable-helper-missing')).toHaveTextContent(
			strings.prompts.relationLabels['child'] ?? ''
		);
	});
});

describe('what a chip hands back', () => {
	it('reports the token, never the label', async () => {
		const onInsert = vi.fn();
		mount(VariableHelper, { props: { onInsert, context: WITH_SIBLING } });

		await fireEvent.click(screen.getByText(strings.prompts.variableSpouse));
		await fireEvent.click(screen.getByText(strings.prompts.variableEachSibling));

		expect(onInsert).toHaveBeenNthCalledWith(1, '{spouse}');
		expect(onInsert).toHaveBeenNthCalledWith(2, '{each sibling}');
	});

	it('inserts an editable placeholder year for the arithmetic chips', async () => {
		const onInsert = vi.fn();
		mount(VariableHelper, { props: { onInsert, context: NO_COLLECTIONS } });

		await fireEvent.click(screen.getByText(strings.prompts.variableAgeIn));
		await fireEvent.click(screen.getByText(strings.prompts.variableYearWhenAge));

		expect(onInsert).toHaveBeenNthCalledWith(1, '{age_in(1972)}');
		expect(onInsert).toHaveBeenNthCalledWith(2, '{year_when_age(30)}');
	});
});
