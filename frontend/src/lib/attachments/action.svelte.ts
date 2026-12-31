import { ApiError } from '#lib/api/client.ts';

/** One attachment REST call at a time, with the shared busy/error copy. The server's own kind
 *  copy wins on 409 (e.g. "That recording belongs to another memory."). */
export class AttachmentAction {
	busy = $state(false);
	error = $state('');
	/** Which action is in flight, so only the button that was pressed says so. */
	running = $state('');
	#fallback: string;
	#onchanged: () => void;

	constructor(fallback: string, onchanged: () => void) {
		this.#fallback = fallback;
		this.#onchanged = onchanged;
	}

	async run(call: () => Promise<unknown>, key = ''): Promise<boolean> {
		this.busy = true;
		this.running = key;
		this.error = '';
		try {
			await call();
			this.#onchanged();
			return true;
		} catch (caught) {
			this.error =
				caught instanceof ApiError && caught.status === 409 ? caught.detail : this.#fallback;
			return false;
		} finally {
			this.busy = false;
			this.running = '';
		}
	}
}
