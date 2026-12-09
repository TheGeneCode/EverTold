/**
 * A recording length as `m:ss` — the recorder's running timer and the pending-recordings list
 * both show it. Minutes are not capped at 59: a recording tops out at 20 minutes, and "20:00"
 * reads more plainly to an elder than "0:20:00". Negative or non-finite input reads as `0:00`.
 */
export function formatClock(ms: number): string {
	const totalSeconds = Number.isFinite(ms) ? Math.max(0, Math.floor(ms / 1000)) : 0;
	const minutes = Math.floor(totalSeconds / 60);
	const seconds = totalSeconds % 60;
	return `${minutes}:${String(seconds).padStart(2, '0')}`;
}
