from __future__ import annotations

import pytest

from evertold_transcriber.models import Unfit, choose_model, needed_mib

NEWER = {"float16", "int8_float16", "int8_float32", "float32"}
OLDER = {"int8_float32", "float32"}


@pytest.mark.parametrize("model", ["large-v3", "medium"])
def test_int8_counts_as_int8_float32(model: str) -> None:
    assert needed_mib(model, "int8") == needed_mib(model, "int8_float32")


@pytest.mark.parametrize(
    ("total", "expected"),
    [
        (8192, ("large-v3", "int8_float16")),
        (6144, ("large-v3", "int8_float16")),
        (4096, ("medium", "int8_float16")),
        (2048, Unfit.TOO_SMALL),
    ],
)
def test_choose_model(total: int, expected: tuple[str, str] | Unfit) -> None:
    assert choose_model(total, NEWER) == expected


@pytest.mark.parametrize(
    ("total", "expected"),
    [
        (8192, ("large-v3", "int8_float32")),
        (6144, ("medium", "int8_float32")),
        (4096, Unfit.TOO_SMALL),
    ],
)
def test_choose_model_older_card(total: int, expected: tuple[str, str] | Unfit) -> None:
    assert choose_model(total, OLDER) == expected


def test_choose_model_too_old_whatever_its_memory() -> None:
    assert choose_model(12288, {"float32"}) is Unfit.TOO_OLD
