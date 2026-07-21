/**
 * The XL text toggle (UX-PRINCIPLES §1). Persisted locally, never server-side: it is a
 * property of the device someone reads on, and an elder must never wait on a network round
 * trip to make words bigger.
 */
export type TextSize = 'normal' | 'xl';

const STORAGE_KEY = 'evertold.textSize';

/**
 * Storage can throw outright — Safari private mode, and any browser with site data blocked.
 * A thrown preference must never take the app down, so every access is guarded and the
 * failure degrades to the default.
 */
function safeStorage(): Storage | null {
	try {
		return typeof localStorage === 'undefined' ? null : localStorage;
	} catch {
		return null;
	}
}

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
