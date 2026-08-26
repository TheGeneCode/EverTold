"""Shared validators used by more than one schema module.

Anything here is needed by two or more domain modules; a helper used by exactly one
belongs next to the models that use it (see `_strip_required_text` in `prompts.py`).
"""


def normalize_optional_email(value: str | None) -> str | None:
    """A shape check, not validation.

    Email is optional and never required anywhere in v1, so `email-validator` is not worth a
    dependency; this only catches an obvious typo. Blank and whitespace mean "not given".
    """
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if "@" not in cleaned:
        raise ValueError("That doesn't look like an email address.")
    return cleaned
