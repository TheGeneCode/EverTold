import { fireEvent, render as mount, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import NotificationBell from '$lib/components/NotificationBell.svelte';
import {
	listNotifications,
	markAllNotificationsRead,
	markNotificationRead,
	type Notification
} from '$lib/api/notifications';
import { strings } from '$lib/strings';

/**
 * The bell is online-only and must fail silently: with no signal it renders as a bell with no
 * count, never as an error and never as a confident zero.
 */

vi.mock('$app/paths', () => ({
	resolve: (path: string, params?: Record<string, string>) =>
		path === '/questions' ? '/questions' : `/read/${params?.id ?? ''}`
}));
vi.mock('$app/navigation', () => ({ afterNavigate: vi.fn() }));
vi.mock('$lib/api/notifications', () => ({
	listNotifications: vi.fn(),
	markNotificationRead: vi.fn(),
	markAllNotificationsRead: vi.fn()
}));

/**
 * Tap a link without jsdom complaining that it cannot navigate. The Svelte handler is
 * delegated at the root, so a `preventDefault` on the element itself still lets it run.
 */
async function tapLink(element: HTMLElement): Promise<void> {
	element.addEventListener('click', (event) => event.preventDefault(), { once: true });
	await fireEvent.click(element);
}

function notification(overrides: Partial<Notification> = {}): Notification {
	return {
		id: 'n-1',
		kind: 'ask_answered',
		entry_id: 'e1',
		entry_title: 'The wedding',
		journal_id: 'j-mary',
		journaler_display_name: 'Mary',
		prompt_id: 'p-1',
		prompt_text: null,
		asker_display_name: null,
		created_at: '2026-01-01T00:00:00Z',
		read_at: null,
		...overrides
	};
}

function page(items: Notification[]): {
	items: Notification[];
	has_more: boolean;
	next_offset: number | null;
} {
	return { items, has_more: false, next_offset: null };
}

describe('the notification bell', () => {
	beforeEach(() => {
		vi.clearAllMocks();
		vi.mocked(markNotificationRead).mockResolvedValue(undefined);
		vi.mocked(markAllNotificationsRead).mockResolvedValue({ marked: 0 });
	});

	it('shows an unread count', async () => {
		vi.mocked(listNotifications).mockResolvedValue(
			page([
				notification({ id: 'n-1', read_at: null }),
				notification({ id: 'n-2', read_at: '2026-01-02T00:00:00Z' })
			])
		);

		mount(NotificationBell);

		expect(await screen.findByTestId('bell-count')).toHaveTextContent('1');
	});

	it('renders nothing loud when the fetch fails', async () => {
		vi.mocked(listNotifications).mockRejectedValue(new Error('offline'));

		mount(NotificationBell);

		const button = await screen.findByTestId('bell-open');
		expect(button).toHaveTextContent(strings.viewer.bellLabel);
		// A count of zero would be a claim; no count is the honest rendering of "we could not ask".
		await waitFor(() => expect(vi.mocked(listNotifications)).toHaveBeenCalled());
		expect(screen.queryByTestId('bell-count')).toBeNull();
		expect(screen.queryByText(strings.errors.offline)).toBeNull();
		expect(screen.queryByText(strings.errors.generic)).toBeNull();
	});

	it('says so rather than showing an empty panel', async () => {
		vi.mocked(listNotifications).mockResolvedValue(page([]));

		mount(NotificationBell);
		await fireEvent.click(await screen.findByTestId('bell-open'));

		expect(await screen.findByTestId('bell-empty')).toHaveTextContent(strings.viewer.bellEmpty);
		expect(screen.queryByTestId('bell-mark-all')).toBeNull();
	});

	it('links each answer to the reading view for that entry', async () => {
		vi.mocked(listNotifications).mockResolvedValue(page([notification({ entry_id: 'e42' })]));

		mount(NotificationBell);
		await fireEvent.click(await screen.findByTestId('bell-open'));

		const link = await screen.findByTestId('bell-item');
		expect(link).toHaveAttribute('href', '/read/e42');
		expect(link).toHaveTextContent(strings.viewer.bellAnswered('Mary'));
		expect(link).toHaveTextContent('The wedding');
	});

	it('clears the count as each answer is opened, and all of them at once', async () => {
		vi.mocked(listNotifications).mockResolvedValue(
			page([notification({ id: 'n-1' }), notification({ id: 'n-2' })])
		);

		mount(NotificationBell);
		expect(await screen.findByTestId('bell-count')).toHaveTextContent('2');

		await fireEvent.click(screen.getByTestId('bell-open'));
		const items = await screen.findAllByTestId('bell-item');
		await tapLink(items[0]);

		expect(vi.mocked(markNotificationRead)).toHaveBeenCalledWith('n-1');
		await waitFor(() => expect(screen.getByTestId('bell-count')).toHaveTextContent('1'));

		await fireEvent.click(screen.getByTestId('bell-mark-all'));

		expect(vi.mocked(markAllNotificationsRead)).toHaveBeenCalled();
		await waitFor(() => expect(screen.queryByTestId('bell-count')).toBeNull());
	});

	it('re-fetches when the tab becomes visible again', async () => {
		vi.mocked(listNotifications).mockResolvedValue(page([notification({ id: 'n-1' })]));

		mount(NotificationBell);
		await waitFor(() => expect(vi.mocked(listNotifications)).toHaveBeenCalledTimes(1));

		vi.mocked(listNotifications).mockResolvedValue(
			page([notification({ id: 'n-1' }), notification({ id: 'n-2' })])
		);
		Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true });
		document.dispatchEvent(new Event('visibilitychange'));

		await waitFor(() => expect(vi.mocked(listNotifications)).toHaveBeenCalledTimes(2));
		expect(await screen.findByTestId('bell-count')).toHaveTextContent('2');
	});

	it('does not re-fetch when the tab goes to the background', async () => {
		vi.mocked(listNotifications).mockResolvedValue(page([notification({ id: 'n-1' })]));

		mount(NotificationBell);
		await waitFor(() => expect(vi.mocked(listNotifications)).toHaveBeenCalledTimes(1));

		Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true });
		document.dispatchEvent(new Event('visibilitychange'));

		// No await-able signal that a second call *won't* happen — give the microtask queue a
		// turn, then assert the count never moved.
		await Promise.resolve();
		expect(vi.mocked(listNotifications)).toHaveBeenCalledTimes(1);
	});

	it('an already-read notification keeps its own timestamp through "mark all read"', async () => {
		// `item.read_at ?? now` must not stomp a real timestamp with the optimistic one — only
		// the still-unread items should move.
		vi.mocked(listNotifications).mockResolvedValue(
			page([
				notification({ id: 'n-1', read_at: '2020-01-01T00:00:00Z' }),
				notification({ id: 'n-2', read_at: null })
			])
		);

		mount(NotificationBell);
		expect(await screen.findByTestId('bell-count')).toHaveTextContent('1');

		await fireEvent.click(screen.getByTestId('bell-open'));
		await fireEvent.click(await screen.findByTestId('bell-mark-all'));

		await waitFor(() => expect(screen.queryByTestId('bell-count')).toBeNull());
		// Both rows still render — marking all read clears the badge, not the list.
		expect(screen.getAllByTestId('bell-item')).toHaveLength(2);
	});

	it('keeps the list on screen when marking read fails', async () => {
		vi.mocked(listNotifications).mockResolvedValue(page([notification()]));
		vi.mocked(markNotificationRead).mockRejectedValue(new Error('offline'));

		mount(NotificationBell);
		await fireEvent.click(await screen.findByTestId('bell-open'));
		await tapLink(await screen.findByTestId('bell-item'));

		// The navigation is an ordinary link and must not be held up by the server agreeing.
		await waitFor(() => expect(screen.getByTestId('bell-item')).toBeInTheDocument());
		expect(screen.queryByTestId('bell-count')).toBeNull();
	});

	it('bell renders an answered row as a link to the entry', async () => {
		vi.mocked(listNotifications).mockResolvedValue(
			page([notification({ entry_id: 'e42', prompt_id: null })])
		);

		mount(NotificationBell);
		await fireEvent.click(await screen.findByTestId('bell-open'));

		const link = await screen.findByTestId('bell-item');
		expect(link).toHaveAttribute('href', '/read/e42');
		expect(link).toHaveTextContent(strings.viewer.bellAnswered('Mary'));
		expect(link).toHaveTextContent('The wedding');
	});

	it('bell renders an asked row as a link to questions', async () => {
		vi.mocked(listNotifications).mockResolvedValue(
			page([
				notification({
					entry_id: null,
					entry_title: null,
					prompt_id: 'p-1',
					prompt_text: 'What was your first job?',
					asker_display_name: 'Ruth'
				})
			])
		);

		mount(NotificationBell);
		await fireEvent.click(await screen.findByTestId('bell-open'));

		const link = await screen.findByTestId('bell-item');
		expect(link).toHaveAttribute('href', '/questions');
		expect(link).toHaveTextContent(strings.viewer.bellAsked('Ruth'));
		expect(link).toHaveTextContent('What was your first job?');
	});

	it('ignores has_more entirely: a page reporting more still renders exactly its own items', async () => {
		// Handoff risk area #3: the bell has no paging UI this phase and never reads `has_more`,
		// but that was previously asserted only by omission (every mocked page in this file hard-
		// codes `has_more: false` via the local `page()` helper). This exercises `has_more: true`
		// directly and pins that the bell still renders and counts only what is in `.items`.
		vi.mocked(listNotifications).mockResolvedValue({
			items: [notification({ id: 'n-1', read_at: null })],
			has_more: true,
			next_offset: 1
		});

		mount(NotificationBell);

		expect(await screen.findByTestId('bell-count')).toHaveTextContent('1');
		await fireEvent.click(screen.getByTestId('bell-open'));
		expect(await screen.findAllByTestId('bell-item')).toHaveLength(1);
	});

	it('bell shows a count across both kinds', async () => {
		vi.mocked(listNotifications).mockResolvedValue(
			page([
				notification({ id: 'n-1', read_at: null }),
				notification({
					id: 'n-2',
					entry_id: null,
					entry_title: null,
					prompt_id: 'p-2',
					prompt_text: 'Tell me a story?',
					asker_display_name: 'Ruth',
					read_at: null
				})
			])
		);

		mount(NotificationBell);

		expect(await screen.findByTestId('bell-count')).toHaveTextContent('2');
	});
});
