"""How much graphics memory each model needs, and which one a card can run."""

from __future__ import annotations

import enum
from collections.abc import Collection

#: Peak graphics memory in MiB while transcribing 59 s of speech, beam 5 (RTX 3070, 2026-12-30).
#: The int8_float32 pair was measured with every decoder retry forced (hard audio), as card memory
#: in use above the level before the model loaded, and rounded up to the next 100.
_PEAK_MIB = {
    ("large-v3", "float16"): 5400,
    ("large-v3", "int8_float16"): 3400,
    ("large-v3", "int8_float32"): 4500,
    ("medium", "int8_float16"): 2000,
    ("medium", "int8_float32"): 2600,
}
HEADROOM_MIB = 1024  # stays free for everything else while a job runs
_DESKTOP_MIB = 1024  # what Windows and a browser typically hold

_MODELS = ("large-v3", "medium")  # best first
_PRECISIONS = ("int8_float16", "int8_float32")  # float16: same speed, 2 GB more


class Unfit(enum.Enum):
    TOO_OLD = "too_old"  # none of our precisions, whatever its memory (GTX 9-series and older)
    TOO_SMALL = "too_small"  # a usable precision, but no model fits beside a desktop


def needed_mib(model: str, compute_type: str) -> int:
    """Free memory a job needs before it may start. An unknown pair counts as the largest.

    >>> needed_mib("medium", "int8") == needed_mib("medium", "int8_float32")
    True
    """
    if compute_type == "int8":  # what an older card turns it into
        compute_type = "int8_float32"
    return _PEAK_MIB.get((model, compute_type), max(_PEAK_MIB.values())) + HEADROOM_MIB


def choose_model(total_mib: int, supported: Collection[str]) -> tuple[str, str] | Unfit:
    """The best (model, precision) this card can run beside a desktop, or why there is none."""
    usable = [precision for precision in _PRECISIONS if precision in supported]
    if not usable:
        return Unfit.TOO_OLD
    for model in _MODELS:
        for precision in usable:
            if needed_mib(model, precision) + _DESKTOP_MIB <= total_mib:
                return model, precision
    return Unfit.TOO_SMALL
