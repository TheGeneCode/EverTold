"""What counts as an emoji, and what to call it in a sentence.

Two jobs, one module, because they are the same question asked twice.

`is_emoji` is a *boundary*, not a convenience: `docs/FUTURE-IDEAS.md` keeps comments deferred
on purpose, and a reaction field that accepts "lovely story Nan" is a comment box that nobody
decided to build. Anything with a letter, a space or a full stop in it is refused.

`describe` exists because an 80-year-old should never be shown a symbol nobody has named for
them. Five curated names cover the defaults — `unicodedata.name("\\u2764")` is
`HEAVY BLACK HEART`, which is accurate and useless read aloud — and everything else falls back
to a cleaned-up Unicode name so an unexpected bicycle still becomes "a bicycle".

Imports nothing from `evertold`. That is deliberate: `models/reaction.py` imports this module
for its `label` property, and a leaf with no project imports cannot create a cycle.
"""

import unicodedata

#: A reaction longer than this is not an emoji, it is a message. Eight leaves room for the
#: longest realistic ZWJ sequence (a four-person family emoji is 7 codepoints with its joiners)
#: without leaving room for a sentence.
MAX_CODEPOINTS = 8

_ZWJ = "‍"
_VS15 = "︎"
_VS16 = "️"
_KEYCAP = "⃣"

#: Skin-tone modifiers (category Sk) and the tag characters flag sequences are built from.
_SKIN_TONES = frozenset(chr(cp) for cp in range(0x1F3FB, 0x1F400))
_TAGS = frozenset(chr(cp) for cp in range(0xE0020, 0xE0080))
_JOINERS = frozenset({_ZWJ, _VS15, _VS16, _KEYCAP}) | _SKIN_TONES | _TAGS

#: The only bases a keycap combiner may legally close ("1⃣", "#⃣", "*⃣").
_KEYCAP_BASES = frozenset("0123456789#*")

#: Unicode general categories a pictograph can carry. `So` is the bulk of emoji; `Sk` covers
#: the skin-tone modifiers and a few standalone marks.
_PICTOGRAPH_CATEGORIES = frozenset({"So", "Sk"})

#: The five defaults, plus the handful whose Unicode name is actively unhelpful. Values are
#: written to drop straight into "⟨name⟩ sent ___".
CURATED: dict[str, str] = {
    "❤️": "a heart",
    "❤": "a heart",
    "\U0001fac2": "a hug",
    "\U0001f60a": "a smile",
    "\U0001f62e": "a surprised face",
    "\U0001f44f": "applause",
    "\U0001f44d": "a thumbs up",
    "\U0001f970": "a smile full of love",
    "\U0001f979": "a face holding back tears",
    "\U0001f622": "a tear",
    "\U0001f602": "a laugh",
    "\U0001f64f": "folded hands",
}

#: Unicode name prefixes that describe the *ink* rather than the thing. Stripped so
#: "HEAVY BLACK HEART" would read "heart" if it ever reached the fallback.
_NOISE_PREFIXES = ("heavy ", "black ", "white ", "large ", "small ", "medium ")


def is_emoji(value: str) -> bool:
    """Whether `value` is one emoji (possibly a sequence) and nothing else.

    Rejects the empty string, anything longer than `MAX_CODEPOINTS`, and any string containing
    a letter, digit (outside a keycap sequence), space, punctuation or control character. At
    least one codepoint must actually be a pictograph — a bare joiner or a lone variation
    selector is not a reaction.
    """
    if not value or len(value) > MAX_CODEPOINTS:
        return False
    if _KEYCAP in value:
        return _is_keycap_sequence(value)
    seen_pictograph = False
    for char in value:
        if char in _JOINERS:
            continue
        if unicodedata.category(char) in _PICTOGRAPH_CATEGORIES:
            seen_pictograph = True
            continue
        return False
    return seen_pictograph


def _is_keycap_sequence(value: str) -> bool:
    """Whether `value` is exactly one keycap sequence — a base digit/`#`/`*`, an optional VS16,
    then the combiner, and nothing else.

    A real Unicode keycap sequence has exactly one base immediately before the combiner; gating
    every digit in the string on "a keycap combiner appears somewhere" (as an earlier version of
    this check did) let a run of raw digits like "1234567⃣" through as if it were one emoji.
    """
    if not value or value[0] not in _KEYCAP_BASES:
        return False
    rest = value[1:]
    return rest == _KEYCAP or rest == _VS16 + _KEYCAP


def describe(value: str) -> str | None:
    """Plain English for one emoji — "a heart", "a bicycle" — or None if it cannot be named.

    None is a real answer, not a failure: a four-person ZWJ family sequence has no single
    Unicode name, and the copy layer says "something" rather than inventing one.
    """
    curated = CURATED.get(value)
    if curated is not None:
        return curated
    stripped = "".join(char for char in value if char not in _JOINERS)
    if len(stripped) != 1:
        return None
    name = unicodedata.name(stripped, "")
    if not name:
        return None
    words = name.lower().replace("-", " ")
    for prefix in _NOISE_PREFIXES:
        if words.startswith(prefix):
            words = words[len(prefix) :]
            break
    if not words:
        return None
    article = "an" if words[0] in "aeiou" else "a"
    return f"{article} {words}"
