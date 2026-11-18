/**
 * Local, device-scoped preferences for the person writing. Persisted locally, never
 * server-side: these are properties of the device someone reads and writes on, and an elder
 * must never wait on a network round trip to make words bigger or to stop being told
 * something they already know.
 */
import { safeStorage } from '#lib/journaler/storage.ts';

export type TextSize = 'normal' | 'xl';

const STORAGE_KEY = 'evertold.textSize';

export function readTextSize(): TextSize {
	try {
		return safeStorage()?.getItem(STORAGE_KEY) === 'xl' ? 'xl' : 'normal';
	} catch {
		return 'normal';
	}
}

export function writeTextSize(size: TextSize): void {
	try {
		safeStorage()?.setItem(STORAGE_KEY, size);
	} catch {
		// A preference that cannot be remembered is still worth applying for this session.
	}
}

/**
 * Drive the whole scale from one attribute on <html>, so no component needs to know the
 * preference exists. `normal` removes the attribute rather than setting a value — that keeps
 * the default path free of any override.
 */
export function applyTextSize(size: TextSize, root: HTMLElement): void {
	if (size === 'xl') root.setAttribute('data-text-size', 'xl');
	else root.removeAttribute('data-text-size');
}

const RESUME_NOTICE_KEY = 'evertold.resumeNoticeOff';

/**
 * Whether the writer has asked not to see the "you were writing this" banner again.
 *
 * Suppresses only the *explanation*, never the resume itself: somebody who has learned what
 * Write does still wants Write to do it. Device-scoped for the same reason the text size is —
 * it is a property of the phone somebody writes on, and an elder must not wait on a network
 * round trip to stop being told something they already know.
 */
export function readResumeNoticeSuppressed(): boolean {
	try {
		return safeStorage()?.getItem(RESUME_NOTICE_KEY) === 'off';
	} catch {
		return false;
	}
}

/**
 * Remember the tick. A storage that will not take it is not an error the writer can act on:
 * the banner is dismissed for this session either way, and it is a footnote, not their story.
 */
export function suppressResumeNotice(): void {
	try {
		safeStorage()?.setItem(RESUME_NOTICE_KEY, 'off');
	} catch {
		// See above — a preference that cannot be remembered is still honoured right now.
	}
}
