/**
 * Client-side "is this an emoji?" — for instant, kind feedback in the free-entry field.
 *
 * This is **not** the gate. `backend/src/evertold/reactions/emoji.py::is_emoji` is, and it is
 * what actually protects the app from becoming a comment box. This exists so somebody typing
 * "lovely story Nan" learns why immediately instead of after a round trip, and so the Send
 * button can be disabled rather than failing.
 *
 * JavaScript has Unicode property escapes, which Python's `re` does not, so this is spelled
 * quite differently from its server twin. That is fine as long as this one stays the *stricter*
 * -feeling of the two: a false rejection here is a moment's friction, a false acceptance is an
 * op the server rejects and the family never sees land.
 */

/** Matches the server's `MAX_CODEPOINTS`. Counted in codepoints, not UTF-16 units. */
export const MAX_CODEPOINTS = 8;

// `\p{Regional_Indicator}` covers flag sequences ("🇬🇧" is two regional-indicator letters) —
// neither Extended_Pictographic nor Emoji_Modifier covers them, so without it a flag would fail
// both the allow-list and the "is there a real symbol here" check below.
//
// Deliberately *not* `\p{Emoji_Component}`: that property also covers plain digits, `#` and
// `*` (the legal keycap bases), which would let "5❤️" through as one "real" pictograph plus one
// "allowed" digit — accepted here, silently dropped by the server's `is_emoji`, which only
// allows a digit/`#`/`*` immediately before the keycap combiner. A real keycap sequence ("3⃣")
// is therefore rejected client-side too; that's the acceptable direction of disagreement this
// module's own docstring calls out — a moment's friction, never a false acceptance.
const ALLOWED = /^(?:\p{Extended_Pictographic}|\p{Emoji_Modifier}|\p{Regional_Indicator}|‍|️|︎)+$/u;
const CONTENT = /\p{Extended_Pictographic}|\p{Regional_Indicator}/u;

export function isEmoji(value: string): boolean {
	if (value === '') return false;
	if ([...value].length > MAX_CODEPOINTS) return false;
	return ALLOWED.test(value) && CONTENT.test(value);
}
