/**
 * Keep the screen still under a finger.
 *
 * A sync can land at any moment, including between a press and its lift. If it changes the height
 * of something above the button being pressed, the button slides away, the lift lands on whatever
 * took its place, and the browser sends no click: the tap is lost without a word. On "Keep this
 * private" that leaves a memory shared that the writer meant to keep to themselves.
 *
 * So anything that can change height *without the person asking for it* is read through
 * `holdDuringPress`. The data itself never waits; only what is painted does.
 */

/** The click normally follows the lift at once. No click comes from a disabled button or a drag. */
const CLICK_GRACE_MS = 400;

let pressed = $state(false);
let listening = false;
let release: ReturnType<typeof setTimeout> | undefined;

function releaseAfter(ms: number): void {
	clearTimeout(release);
	release = setTimeout(() => (pressed = false), ms);
}

function listen(): void {
	if (listening || typeof window === 'undefined') return;
	listening = true;
	// Capture, so a handler that stops propagation cannot leave the screen held.
	const options = { capture: true, passive: true };
	window.addEventListener(
		'pointerdown',
		(event) => {
			// A right-click opens a menu that can swallow its own pointerup.
			if (!event.isPrimary || event.button !== 0) return;
			clearTimeout(release);
			pressed = true;
		},
		options
	);
	window.addEventListener(
		'pointerup',
		(event) => {
			if (event.isPrimary) releaseAfter(CLICK_GRACE_MS);
		},
		options
	);
	// A task later, not now: the tapped control's own handler has to run before anything moves.
	window.addEventListener('click', () => releaseAfter(0), options);
	// The press became a scroll, or the page lost it: no click is coming.
	window.addEventListener('pointercancel', () => releaseAfter(0), options);
	window.addEventListener('blur', () => releaseAfter(0));
}

/**
 * `read()`, except that while a finger is down it stays at the value it had when the press began.
 * It catches up, to the latest value only, as soon as the tap has been delivered.
 *
 * Call it while a component initialises, like any rune.
 */
export function holdDuringPress<T>(read: () => T): { readonly current: T } {
	listen();
	let seen = false;
	let last: T;
	const held = $derived.by(() => {
		// While held, `pressed` is the only dependency, so lifting is the only thing that updates it.
		if (pressed && seen) return last;
		seen = true;
		return (last = read());
	});
	return {
		get current() {
			return held;
		}
	};
}
