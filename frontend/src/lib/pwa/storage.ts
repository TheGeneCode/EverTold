/**
 * Ask the browser to exempt our data from eviction.
 *
 * RESEARCH §2: iOS evicts script-writable storage after 7 days of not visiting, and a
 * Home-Screen web app gets a separate, far more durable counter. The mirror is disposable
 * either way (it re-pulls from cursor 0), but the OUTBOX is not — it holds writes the server
 * has never seen, and losing it would lose a memory. That is what this is protecting.
 *
 * Best-effort by design: Safari grants it silently on installed apps and refuses elsewhere,
 * and there is nothing useful to tell an 80-year-old about the outcome. Never surfaced.
 */
export async function requestPersistence(): Promise<boolean> {
	try {
		if (typeof navigator === 'undefined' || navigator.storage?.persist === undefined) {
			return false;
		}
		if (await navigator.storage.persisted()) return true;
		return await navigator.storage.persist();
	} catch {
		return false;
	}
}
