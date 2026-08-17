"""Pure unit tests for emoji validation and description.

No database, no fixtures — just the two pure functions in `reactions.emoji`.
"""

from evertold.reactions.emoji import MAX_CODEPOINTS, describe, is_emoji


def test_defaults_are_emoji() -> None:
    """The five canned defaults all pass is_emoji."""
    for emoji in ["❤️", "🫂", "😊", "😮", "👏"]:
        assert is_emoji(emoji), f"{emoji!r} should be an emoji"


def test_sequences_and_modifiers_are_emoji() -> None:
    """Skin-tone modifiers, ZWJ sequences, flags, and keycaps all count as emoji."""
    assert is_emoji("👍🏽")  # thumbs up + skin tone modifier
    assert is_emoji("👨‍👩‍👧")  # ZWJ family sequence
    assert is_emoji("🇬🇧")  # regional indicator flag
    assert is_emoji("1️⃣")  # keycap digit


def test_text_is_not_emoji() -> None:
    """Anything with a letter, digit (outside keycap), space, or punctuation rejects."""
    assert not is_emoji("lovely story")
    assert not is_emoji("❤️ lovely")
    assert not is_emoji("a")
    assert not is_emoji("5")
    assert not is_emoji("")
    assert not is_emoji(" ")
    assert not is_emoji(".")


def test_overlong_is_not_emoji() -> None:
    """More than 8 codepoints is rejected (message, not emoji)."""
    nine_hearts = "❤️" * 9  # Each ❤️ is 2 codepoints: ❤ + variation selector
    # 18 total codepoints, well over the 8-codepoint limit
    assert not is_emoji(nine_hearts)


def test_bare_joiner_is_not_emoji() -> None:
    """A lone ZWJ or variation selector, with no pictograph, is not a reaction."""
    assert not is_emoji("‍")  # lone ZWJ (zero-width joiner)
    assert not is_emoji("️")  # lone variation selector 16


def test_curated_names() -> None:
    """Curated emoji names are returned exactly."""
    assert describe("❤️") == "a heart"
    assert describe("\U0001fac2") == "a hug"  # 🫂


def test_fallback_name() -> None:
    """Unicode names are lowercased and normalized."""
    assert describe("🚲") == "a bicycle"


def test_fallback_article() -> None:
    """Names starting with vowels get 'an', others get 'a'."""
    assert describe("⚓") == "an anchor"


def test_unnameable_sequence() -> None:
    """A ZWJ sequence with no single Unicode name returns None."""
    assert describe("👨‍👩‍👧") is None


def test_exactly_max_codepoints_is_emoji() -> None:
    """A sequence at exactly MAX_CODEPOINTS is still accepted (the boundary is inclusive)."""
    value = "❤️" * (MAX_CODEPOINTS // 2)  # heart + VS16, repeated to hit 8 codepoints exactly.
    assert len(value) == MAX_CODEPOINTS
    assert is_emoji(value)


def test_one_over_max_codepoints_is_not_emoji() -> None:
    """One codepoint past MAX_CODEPOINTS is rejected, even though every codepoint is valid."""
    value = "❤️" * (MAX_CODEPOINTS // 2) + "❤"
    assert len(value) == MAX_CODEPOINTS + 1
    assert not is_emoji(value)


def test_bare_keycap_combiner_is_not_emoji() -> None:
    """A keycap combiner with no preceding base digit is not a reaction.

    It falls through the joiner branch (the combiner is itself in `_JOINERS`) rather than
    being explicitly rejected, so it is worth pinning down: `seen_pictograph` must stay
    False when the combiner never actually closes a base digit.
    """
    assert not is_emoji("⃣")


def test_keycap_hash_and_star_bases_are_emoji() -> None:
    """The two non-digit keycap bases (# and *) work the same as a digit base."""
    assert is_emoji("#⃣")
    assert is_emoji("*⃣")


def test_reversed_keycap_order_is_not_emoji() -> None:
    """A combiner *before* its base digit does not confirm a pictograph.

    `seen_keycap_base` is only set when the digit is walked before the combiner, so a
    reversed sequence should behave like a bare combiner (rejected).
    """
    assert not is_emoji("⃣1")


def test_keycap_sequence_with_two_base_digits_is_wrongly_accepted() -> None:
    """BUG: two base digits before one keycap combiner is not a real Unicode keycap sequence.

    A real keycap sequence has exactly one base character (a single digit, `#`, or `*`)
    before the combiner (e.g. "1⃣"). `is_emoji` gates *every* digit in the string on merely
    `has_keycap` (whether a keycap combiner appears anywhere), not on a 1:1 base-to-combiner
    pairing — so "12⃣" (two digits, one combiner) is incorrectly accepted as if it were one
    emoji. This assertion documents the *correct* behavior and is expected to fail against
    the current implementation.
    """
    assert not is_emoji("12⃣")


def test_keycap_combiner_does_not_license_an_arbitrary_digit_string() -> None:
    """BUG: a keycap combiner anywhere in the string licenses every digit in the string.

    Concretely, "1234567⃣" is 7 raw digits followed by a single keycap combiner (8
    codepoints total, within `MAX_CODEPOINTS`). `is_emoji`'s own docstring says a digit is
    only allowed "outside a keycap sequence" is rejected — but a 7-digit run is obviously
    not "a keycap sequence"; only the last digit is adjacent to the combiner. This is
    exactly the free-text-comment-box failure mode `is_emoji` exists to prevent. This
    assertion documents the *correct* behavior and is expected to fail against the current
    implementation.
    """
    assert not is_emoji("1234567⃣")


def test_describe_skin_tone_modifier_alone_is_none() -> None:
    """A skin-tone modifier with nothing else strips to the empty string, not a single char."""
    assert describe("\U0001f3fb") is None
