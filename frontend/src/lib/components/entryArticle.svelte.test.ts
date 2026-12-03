import { render, screen } from '@testing-library/svelte';
import { createRawSnippet } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import EntryArticle from '#lib/components/EntryArticle.svelte';
import { toMirrorEntry } from '#lib/sync/db.ts';
import { makeEntry } from '#lib/sync/test-helpers.ts';

const children = createRawSnippet(() => ({ render: () => '<p data-testid="child">child</p>' }));
const viewerIds = {
	article: 'viewer-entry-read',
	body: 'viewer-entry-body',
	sparked: 'viewer-entry-sparked',
	occurred: 'viewer-entry-occurred'
};
const journalerIds = { article: 'entry-read', body: 'entry-body-read' };

function props(overrides: Record<string, unknown> = {}) {
	return {
		entry: toMirrorEntry(makeEntry()),
		query: '',
		sparkedByLabel: 'Sparked by',
		testIds: viewerIds,
		children,
		...overrides
	};
}

describe('EntryArticle', () => {
	beforeEach(() => {
		vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(() => {});
	});

	afterEach(() => {
		vi.restoreAllMocks();
	});

	it('renders heading, date, highlighted body and children inside the article', () => {
		const entry = toMirrorEntry(
			makeEntry({
				title: 'Kitchen',
				body: 'the old kitchen',
				occurred_precision: 'era',
				era_label: 'Childhood'
			})
		);
		render(EntryArticle, { props: props({ entry, query: 'kitchen' }) });

		const article = screen.getByTestId('viewer-entry-read');
		expect(screen.getByRole('heading', { name: 'Kitchen' })).toBeTruthy();
		expect(screen.getByTestId('viewer-entry-occurred').textContent).toContain('Childhood');
		expect(screen.getByTestId('viewer-entry-body').querySelector('mark')).not.toBeNull();
		expect(article.contains(screen.getByTestId('child'))).toBe(true);
	});

	it('shows no sparked-by line when no prompt sparked it', () => {
		render(EntryArticle, { props: props() });
		expect(screen.queryByTestId('viewer-entry-sparked')).toBeNull();
	});

	it('shows the sparked-by line with its label', () => {
		const entry = toMirrorEntry(makeEntry({ answered_prompt_text: 'Where did you grow up?' }));
		render(EntryArticle, { props: props({ entry }) });
		const line = screen.getByTestId('viewer-entry-sparked');
		expect(line.textContent).toContain('Sparked by');
		expect(line.textContent).toContain('Where did you grow up?');
	});

	it.each([
		[false, 0],
		[true, 1]
	])('with showBadge=%s renders %i draft badges', (showBadge, count) => {
		render(EntryArticle, { props: props({ showBadge }) });
		expect(screen.queryAllByTestId('badge-draft')).toHaveLength(count);
	});

	it('leaves the attribute off when an optional testid is omitted', () => {
		const entry = toMirrorEntry(makeEntry({ answered_prompt_text: 'Where did you grow up?' }));
		const { container } = render(EntryArticle, {
			props: props({ entry, testIds: journalerIds })
		});
		expect(container.querySelector('[data-testid="undefined"]')).toBeNull();
		const line = container.querySelector('[data-print="question"]');
		expect(line).not.toBeNull();
		expect(line?.hasAttribute('data-testid')).toBe(false);
	});
});
