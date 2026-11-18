import { describe, expect, it } from 'vitest';
import { isEmoji } from '#lib/reactions/emoji.ts';

describe('isEmoji', () => {
	it.each(['❤️', '🫂', '😊', '😮', '👏'])('accepts the five defaults (%s)', (value) => {
		expect(isEmoji(value)).toBe(true);
	});

	it.each(['👍🏽', '👨‍👩‍👧', '🇬🇧'])('accepts modifiers and sequences (%s)', (value) => {
		expect(isEmoji(value)).toBe(true);
	});

	it.each(['lovely', '❤️ lovely', '', ' ', '5'])('rejects text (%s)', (value) => {
		expect(isEmoji(value)).toBe(false);
	});

	it('rejects overlong input', () => {
		expect(isEmoji('❤️'.repeat(9))).toBe(false);
	});

	describe('digit/#/* smuggled alongside a real emoji', () => {
		// BUG (phase-5 handoff risk area #1): `0-9`, `#` and `*` carry the Unicode
		// `Emoji_Component` property (they are legal *keycap bases*), so `ALLOWED` accepts them
		// on their own merits — but `CONTENT` only demands *some* Extended_Pictographic or
		// Regional_Indicator character appear *anywhere* in the string, not that the whole string
		// be that one pictograph. A digit tacked onto a real emoji therefore satisfies both
		// checks. `backend/src/evertold/reactions/emoji.py::is_emoji` does not have this hole —
		// `_is_keycap_sequence` only accepts a base immediately followed by the keycap combiner,
		// so a bare digit next to an unrelated pictograph fails its per-character category loop.
		// A family member sending "5❤️" (e.g. a stray keypress) is told the app accepted their
		// reaction, then the server silently drops the op — exactly the "false acceptance" this
		// module's own docstring says must not happen. These assertions encode the *server's*
		// (correct) answer, so they currently fail against `isEmoji` — that failure is the
		// finding, not a mistake in the test.
		it.each(['5❤️', '#❤️', '*🎉', '1😀'])(
			'rejects %s (digit/#/* is not part of a keycap)',
			(value) => {
				expect(isEmoji(value)).toBe(false);
			}
		);
	});

	describe('regional indicators and keycaps — current (pinned) behavior', () => {
		// A lone regional-indicator letter is not a flag — a flag is a *pair*. `ALLOWED` and
		// `CONTENT` both accept a single one anyway. This mirrors the server: regional-indicator
		// codepoints carry Unicode general category `So`, the same category ordinary pictographs
		// use, so `is_emoji`'s per-character category loop accepts a lone letter too. Client and
		// server agree (both wrong, in the sense of "is this a complete flag"), so this is not a
		// phase-5 regression or a false-acceptance the server would reject — pinning current,
		// shared behavior rather than treating it as a new bug in `emoji.ts`.
		it('accepts a lone regional-indicator letter (not a real flag, but matches the server)', () => {
			expect(isEmoji('\u{1F1EC}')).toBe(true);
		});

		it('accepts an odd number of regional indicators (one orphan letter, not a flag pair)', () => {
			expect(isEmoji('\u{1F1EC}\u{1F1E7}\u{1F1EB}')).toBe(true);
		});

		// The inverse mismatch: a real keycap sequence ("3⃣") the server accepts is rejected
		// here, because `CONTENT` only recognizes Extended_Pictographic/Regional_Indicator, and
		// neither a keycap base digit nor the combining enclosing keycap mark is either. This is
		// the *acceptable* direction of client/server disagreement per this module's own
		// docstring ("a false rejection here is a moment's friction") — pinned, not a bug to fix.
		it('rejects a valid keycap sequence the server would accept (client is stricter, by design)', () => {
			expect(isEmoji('3⃣')).toBe(false);
		});
	});
});
