import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import PromptComposer from '#lib/components/PromptComposer.svelte';
import { buildContext, type FactContext } from '#lib/prompts/facts.ts';
import { hometown, member, self } from '#lib/prompts/test-helpers.ts';
import { strings } from '#lib/strings.ts';

/**
 * The composer's job is that nobody queues four questions believing they queued one.
 *
 * Everything here goes through the *local* engine, so these are also the tests that prove the
 * preview works with no network at all.
 */

const TEST_ID = 'prompt-composer';

function contextWithSiblings(count: number): FactContext {
	return buildContext([
		self('Marjorie', 1942),
		hometown('Dayton'),
		...Array.from({ length: count }, (_unused, index) =>
			member(`fact-sib-${index}`, `Sibling ${index}`, 'sibling', 1930 + index)
		)
	]);
}

async function type(value: string): Promise<void> {
	await fireEvent.input(screen.getByTestId(`${TEST_ID}-text`), { target: { value } });
}

async function submit(): Promise<void> {
	await fireEvent.submit(screen.getByTestId(TEST_ID));
}

function textarea(): HTMLTextAreaElement {
	return screen.getByTestId(`${TEST_ID}-text`) as HTMLTextAreaElement;
}

function submitButton(): HTMLButtonElement {
	return screen.getByTestId(`${TEST_ID}-submit`) as HTMLButtonElement;
}

describe('the live preview', () => {
	it('composer shows the concrete sentence for a plain template', async () => {
		mount(PromptComposer, { props: { onsubmit: vi.fn(), context: contextWithSiblings(0) } });

		await type('What was {hometown} like when you were {age_in(1972)}?');

		expect(screen.getByTestId(`${TEST_ID}-preview-text`)).toHaveTextContent(
			'What was Dayton like when you were 30?'
		);
		expect(screen.queryByTestId(`${TEST_ID}-preview-missing`)).toBeNull();
	});

	it('composer shows the degraded sentence and a missing note', async () => {
		// A journal that knows who they are but not where they grew up.
		const context = buildContext([self('Marjorie', 1942)]);
		mount(PromptComposer, { props: { onsubmit: vi.fn(), context } });

		await type('Tell me about {hometown}.');

		const preview = screen.getByTestId(`${TEST_ID}-preview-text`);
		expect(preview.textContent).toBe('Tell me about.');
		expect(preview.textContent).not.toMatch(/[{}]/);
		expect(screen.getByTestId(`${TEST_ID}-preview-missing`)).toHaveTextContent(
			strings.prompts.variableHometown
		);
	});

	it('composer counts fan-out questions', async () => {
		mount(PromptComposer, {
			props: { onsubmit: vi.fn(), onfanout: vi.fn(), context: contextWithSiblings(4) }
		});

		await type('A memory of {each sibling}?');

		expect(screen.getByTestId(`${TEST_ID}-preview-count`)).toHaveTextContent(
			'This will become 4 questions'
		);
		expect(screen.getAllByTestId(`${TEST_ID}-preview-item`)).toHaveLength(4);
		expect(submitButton()).toHaveTextContent('Add all 4 questions');
	});

	it('composer counts one question in the singular', async () => {
		mount(PromptComposer, {
			props: { onsubmit: vi.fn(), onfanout: vi.fn(), context: contextWithSiblings(1) }
		});

		await type('A memory of {each sibling}?');

		expect(screen.getByTestId(`${TEST_ID}-preview-count`)).toHaveTextContent(
			'This will become 1 question'
		);
		expect(screen.getAllByTestId(`${TEST_ID}-preview-item`)).toHaveLength(1);
	});

	it('composer explains an empty collection', async () => {
		mount(PromptComposer, {
			props: { onsubmit: vi.fn(), onfanout: vi.fn(), context: contextWithSiblings(0) }
		});

		await type('A memory of {each sibling}?');

		expect(screen.getByTestId(`${TEST_ID}-preview-empty`)).toHaveTextContent(
			strings.prompts.relationLabels['sibling'] ?? ''
		);
		expect(submitButton()).toBeDisabled();
		expect(screen.getByTestId(`${TEST_ID}-blocked`)).toBeInTheDocument();
	});

	it('composer renders no helper without a context', async () => {
		mount(PromptComposer, { props: { onsubmit: vi.fn() } });

		await type('A memory of {each sibling}?');

		expect(screen.queryByTestId(`${TEST_ID}-variables`)).toBeNull();
		expect(screen.queryByTestId(`${TEST_ID}-preview`)).toBeNull();
		// Existing behaviour intact: with no context there is no fan-out routing to block on.
		expect(submitButton()).toBeEnabled();
	});

	it('keeps a fan-out template submittable when the {each} lives inside a dropped clause', async () => {
		// The clause containing the unresolvable {each sibling} is dropped whole (an optional
		// clause failing is the designed-for outcome), so the plain sentence still stands on its
		// own even though the collection is empty. `blocked` must not refuse this just because
		// the raw text happens to be a fan-out template.
		const onsubmit = vi.fn().mockResolvedValue(undefined);
		const onfanout = vi.fn();
		mount(PromptComposer, { props: { onsubmit, onfanout, context: contextWithSiblings(0) } });

		await type('A quiet day.[[ Tell me about {each sibling} today.]]');

		expect(screen.getByTestId(`${TEST_ID}-preview-empty`)).toBeInTheDocument();
		expect(submitButton()).toBeEnabled();
		expect(screen.queryByTestId(`${TEST_ID}-blocked`)).toBeNull();

		await submit();

		expect(onsubmit).toHaveBeenCalledWith('A quiet day.[[ Tell me about {each sibling} today.]]');
		expect(onfanout).not.toHaveBeenCalled();
	});

	it('blocks submit and names fanoutMultiple for two different each-groups', async () => {
		const context = buildContext([
			self('Marjorie', 1942),
			member('fact-alan', 'Alan', 'sibling', 1938),
			member('fact-kim', 'Kim', 'child', 1968)
		]);
		mount(PromptComposer, {
			props: { onsubmit: vi.fn(), onfanout: vi.fn(), context }
		});

		await type('{each sibling} and {each child}?');

		expect(screen.getByTestId(`${TEST_ID}-blocked`)).toHaveTextContent(
			strings.prompts.fanoutMultiple
		);
		expect(submitButton()).toBeDisabled();
	});
});

describe('submit routing', () => {
	it('composer routes a fan-out to onfanout', async () => {
		const onsubmit = vi.fn();
		const onfanout = vi.fn().mockResolvedValue(undefined);
		mount(PromptComposer, { props: { onsubmit, onfanout, context: contextWithSiblings(2) } });

		await type('A memory of {each sibling}?');
		await submit();

		expect(onfanout).toHaveBeenCalledWith('A memory of {each sibling}?');
		expect(onsubmit).not.toHaveBeenCalled();
	});

	it('composer routes plain text to onsubmit', async () => {
		const onsubmit = vi.fn().mockResolvedValue(undefined);
		const onfanout = vi.fn();
		mount(PromptComposer, { props: { onsubmit, onfanout, context: contextWithSiblings(2) } });

		await type('What was {hometown} like?');
		await submit();

		expect(onsubmit).toHaveBeenCalledWith('What was {hometown} like?');
		expect(onfanout).not.toHaveBeenCalled();
	});

	it('composer disables fan-out submit with no handler', async () => {
		const onsubmit = vi.fn();
		mount(PromptComposer, { props: { onsubmit, onfanout: null, context: contextWithSiblings(2) } });

		await type('A memory of {each sibling}?');

		expect(submitButton()).toBeDisabled();
		expect(screen.getByTestId(`${TEST_ID}-blocked`)).toHaveTextContent(
			strings.prompts.fanoutNeedsConnection
		);

		await submit();

		// The typed words are the one thing that must never be thrown away.
		expect(textarea().value).toBe('A memory of {each sibling}?');
		expect(onsubmit).not.toHaveBeenCalled();
	});

	it('blocks a fan-out while offline and allows it again on reconnect', async () => {
		const onLine = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(true);
		try {
			mount(PromptComposer, {
				props: { onsubmit: vi.fn(), onfanout: vi.fn(), context: contextWithSiblings(2) }
			});
			await type('A memory of {each sibling}?');
			expect(submitButton()).toBeEnabled();

			onLine.mockReturnValue(false);
			await fireEvent(window, new Event('offline'));
			expect(submitButton()).toBeDisabled();
			expect(screen.getByText(strings.prompts.fanoutNeedsConnection)).toBeInTheDocument();

			onLine.mockReturnValue(true);
			await fireEvent(window, new Event('online'));
			expect(submitButton()).toBeEnabled();
		} finally {
			onLine.mockRestore();
		}
	});

	it('composer keeps the text when submit fails', async () => {
		const onsubmit = vi.fn().mockRejectedValue(new Error('offline'));
		mount(PromptComposer, { props: { onsubmit, context: contextWithSiblings(0) } });

		await type('What was {hometown} like?');
		await submit();

		const error = await screen.findByTestId(`${TEST_ID}-error`);
		expect(error).toHaveAttribute('role', 'status');
		expect(textarea().value).toBe('What was {hometown} like?');
	});

	it('clears the box once the caller has accepted the question', async () => {
		const onsubmit = vi.fn().mockResolvedValue(undefined);
		mount(PromptComposer, { props: { onsubmit, context: contextWithSiblings(0) } });

		await type('What was {hometown} like?');
		await submit();

		await vi.waitFor(() => expect(textarea().value).toBe(''));
	});

	it('never calls onsubmit twice for a rapid double submit while the first is in flight', async () => {
		let resolveFirst: (() => void) | undefined;
		const onsubmit = vi.fn(
			() =>
				new Promise<void>((resolve) => {
					resolveFirst = resolve;
				})
		);
		mount(PromptComposer, { props: { onsubmit, context: contextWithSiblings(0) } });

		await type('What was {hometown} like?');
		// The first submit sets `busy` synchronously before it awaits its handler, so a second
		// dispatch that lands before the promise settles must be a no-op inside the handler
		// itself -- not merely blocked by the disabled attribute, which a fast double-tap can
		// race past.
		await submit();
		await submit();

		expect(onsubmit).toHaveBeenCalledTimes(1);

		resolveFirst?.();
		await vi.waitFor(() => expect(textarea().value).toBe(''));
	});
});

describe('the variable helper', () => {
	it('variable helper inserts at the caret', async () => {
		mount(PromptComposer, { props: { onsubmit: vi.fn(), context: contextWithSiblings(0) } });

		await type('Tell me about  today.');
		const box = textarea();
		box.setSelectionRange(14, 14);

		const chip = screen.getByText(strings.prompts.variableSpouse);
		await fireEvent.click(chip);

		expect(textarea().value).toBe('Tell me about {spouse} today.');
		await vi.waitFor(() => expect(textarea().selectionStart).toBe(14 + '{spouse}'.length));
	});

	it('refuses an insert that would push the question past the length limit', async () => {
		mount(PromptComposer, { props: { onsubmit: vi.fn(), context: contextWithSiblings(0) } });

		const long = 'a'.repeat(280);
		await type(long);
		textarea().setSelectionRange(280, 280);

		await fireEvent.click(screen.getByText(strings.prompts.variableSpouse));

		expect(textarea().value).toBe(long);
	});

	it('inserts at offset 0 without dropping the leading character', async () => {
		mount(PromptComposer, { props: { onsubmit: vi.fn(), context: contextWithSiblings(0) } });

		await type('is where they grew up.');
		textarea().setSelectionRange(0, 0);

		await fireEvent.click(screen.getByText(strings.prompts.variableHometown));

		expect(textarea().value).toBe('{hometown}is where they grew up.');
		await vi.waitFor(() => expect(textarea().selectionStart).toBe('{hometown}'.length));
	});

	it('replaces an active selection rather than inserting alongside it', async () => {
		mount(PromptComposer, { props: { onsubmit: vi.fn(), context: contextWithSiblings(0) } });

		await type('Tell me about PLACEHOLDER today.');
		const start = 'Tell me about '.length;
		const end = start + 'PLACEHOLDER'.length;
		textarea().setSelectionRange(start, end);

		await fireEvent.click(screen.getByText(strings.prompts.variableHometown));

		expect(textarea().value).toBe('Tell me about {hometown} today.');
	});
});

describe('voice forwarding', () => {
	// PromptComposer itself has no first-person/third-person copy -- `voice` passes straight
	// through to VariableHelper. This is the one test that proves the prop actually makes that
	// trip rather than being silently dropped between the two components' `$props()`.
	it('forwards voice="self" to the variable helper', () => {
		mount(PromptComposer, {
			props: { onsubmit: vi.fn(), context: contextWithSiblings(0), voice: 'self' }
		});

		expect(screen.getByText(strings.prompts.variableHelperTitleSelf)).toBeInTheDocument();
		expect(screen.getByText(strings.prompts.variableHometownSelf)).toBeInTheDocument();
		expect(screen.queryByText(strings.prompts.variableHelperTitle)).toBeNull();
	});

	it('keeps the third-person default when voice is not passed, for the admin composer', () => {
		mount(PromptComposer, { props: { onsubmit: vi.fn(), context: contextWithSiblings(0) } });

		expect(screen.getByText(strings.prompts.variableHelperTitle)).toBeInTheDocument();
		expect(screen.queryByText(strings.prompts.variableHelperTitleSelf)).toBeNull();
	});
});

describe('initialText and primary', () => {
	it('prefills the box from initialText and leaves submit enabled', () => {
		mount(PromptComposer, { props: { onsubmit: vi.fn(), initialText: 'Hi?' } });

		expect(textarea().value).toBe('Hi?');
		expect(submitButton()).toBeEnabled();
	});

	it('drops data-primary when primary is false, and carries it by default', () => {
		mount(PromptComposer, { props: { onsubmit: vi.fn(), primary: false } });

		expect(submitButton()).not.toHaveAttribute('data-primary');
	});

	it('carries data-primary by default', () => {
		mount(PromptComposer, { props: { onsubmit: vi.fn() } });

		expect(submitButton()).toHaveAttribute('data-primary');
	});
});

describe('context arriving after mount', () => {
	it('shows the helper and preview once a null context is replaced', async () => {
		const { rerender } = mount(PromptComposer, { props: { onsubmit: vi.fn() } });

		expect(screen.queryByTestId(`${TEST_ID}-variables`)).toBeNull();

		await type('Tell me about {hometown}.');
		expect(screen.queryByTestId(`${TEST_ID}-preview`)).toBeNull();

		// The journaler screen loads `confirmedFacts` in the same effect that loads the pile,
		// so `context` starts null and flips to a real value asynchronously after mount.
		await rerender({ context: contextWithSiblings(0) });

		expect(screen.getByTestId(`${TEST_ID}-variables`)).toBeInTheDocument();
		expect(screen.getByTestId(`${TEST_ID}-preview-text`)).toHaveTextContent(
			'Tell me about Dayton.'
		);
	});
});
