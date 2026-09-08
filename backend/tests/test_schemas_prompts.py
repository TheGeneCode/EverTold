"""Exhaustive cells for the composer text rule, asserted on the schema, not the route.

Every composer input (`PromptComposeIn.text`, `ViewerAskIn.text`, `PromptPreviewIn` and
`FanoutComposeIn`'s `template_text`) shares one pure rule: `_strip_required_text` plus a
1-280 length bound. Because the rule is pure, its boundary cells belong here rather than
behind `client`/`db_session` -- the endpoint keeps one case per branch instead (validation
rejection, authorisation refusal, success). See `docs/TEST-PERFORMANCE.md` §T6.
"""

import pytest
from pydantic import ValidationError

from evertold.api.schemas.prompts import (
    FanoutComposeIn,
    PromptComposeIn,
    PromptPreviewIn,
    ViewerAskIn,
)


def test_compose_in_rejects_text_past_the_cap() -> None:
    with pytest.raises(ValidationError):
        PromptComposeIn.model_validate({"text": "q" * 281})


def test_compose_in_accepts_text_at_exactly_the_cap() -> None:
    """`max_length=280` boundary: the previous test only proves 281 is refused. Without this,
    a future off-by-one (e.g. `> 280` accidentally written `>= 280`) would ship unnoticed."""
    model = PromptComposeIn.model_validate({"text": "q" * 280})

    assert len(model.text) == 280


def test_compose_in_accepts_a_single_character() -> None:
    """`min_length=1` boundary, the "at min" cell the blank-text tests below don't cover."""
    model = PromptComposeIn.model_validate({"text": "q"})

    assert model.text == "q"


@pytest.mark.parametrize(
    "blank",
    [
        " ",
        "   ",
        "\t\n\r",
        " ",  # NBSP -- Python's str.strip() treats it as whitespace, unlike JS trim().
        "　",  # ideographic space
        " ",  # line separator
        "   　  ",
    ],
)
def test_compose_in_rejects_every_flavour_of_whitespace_only_text(blank: str) -> None:
    with pytest.raises(ValidationError):
        PromptComposeIn.model_validate({"text": blank})


def test_compose_in_accepts_a_zero_width_space_as_visible_text() -> None:
    """Documents a real gap in the "no blank row" guard (`PromptComposeIn` docstring):
    `str.strip()` only removes characters where `str.isspace()` is True, and U+200B ZERO
    WIDTH SPACE is not one of them (confirmed: `"\\u200b".isspace()` is False). A Steward
    who pastes one lands a question that is exactly as blank to the elder as `"   "` would
    have been, but sails past the guard meant to catch that. Locking in current behaviour so
    a future tightening of the strip (e.g. to Unicode category Cf/Zs) is a deliberate,
    visible change rather than an accidental one."""
    model = PromptComposeIn.model_validate({"text": "​"})

    assert model.text == "​"


def test_compose_in_strips_surrounding_whitespace() -> None:
    model = PromptComposeIn.model_validate({"text": "  Tell me about Nan.  "})

    assert model.text == "Tell me about Nan."


@pytest.mark.parametrize(
    "model, field",
    [
        (PromptComposeIn, "text"),
        (ViewerAskIn, "text"),
        (PromptPreviewIn, "template_text"),
        (FanoutComposeIn, "template_text"),
    ],
)
def test_every_composer_input_shares_the_text_rule(model: type, field: str) -> None:
    """`_strip_required_text` is bound to four models by hand (`prompts.py:83, 101, 190,
    241`); a fifth composer added without the `field_validator` line would otherwise ship
    silently."""
    with pytest.raises(ValidationError):
        model.model_validate({field: "   "})

    validated = model.model_validate({field: "  ok  "})

    assert getattr(validated, field) == "ok"
