from __future__ import annotations

from dataclasses import dataclass

import pytest

from evertold_transcriber import gate
from evertold_transcriber.gate import Gate
from evertold_transcriber.windows import CardReading

NEED = 3000


def _card(free: int = 6000, load: float = 3.0) -> CardReading:
    return CardReading(free_mib=free, total_mib=8192, load_percent=load)


@dataclass
class Pc:
    card: CardReading | None
    full_screen: bool = False
    battery: bool = False

    def gate(self, busy_percent: float = 15.0) -> Gate:
        return Gate(
            NEED,
            busy_percent=busy_percent,
            read_card=lambda: self.card,
            full_screen=lambda: self.full_screen,
            on_battery=lambda: self.battery,
        )


def test_may_start_needs_four_quiet_checks() -> None:
    checks = Pc(_card()).gate()

    assert [checks.may_start() for _ in range(5)] == [gate.SETTLING] * 3 + [None, None]


def test_busy_moment_restarts_the_count() -> None:
    pc = Pc(_card())
    checks = pc.gate()
    for _ in range(3):
        checks.may_start()
    pc.card = _card(load=90)
    assert checks.may_start() == gate.BUSY
    pc.card = _card()

    assert checks.may_start() == gate.SETTLING


@pytest.mark.parametrize(
    ("pc", "expected"),
    [
        (Pc(_card(), full_screen=True, battery=True), gate.ON_BATTERY),
        (Pc(None, full_screen=True), gate.FULL_SCREEN),
        (Pc(None), gate.UNREADABLE),
        (Pc(_card(free=NEED - 1, load=90)), gate.NO_ROOM),
        (Pc(_card(free=NEED)), None),
        (Pc(_card(load=14.9)), None),
        (Pc(_card(load=15.0)), gate.BUSY),
    ],
)
def test_busy_reason_order_and_edges(pc: Pc, expected: str | None) -> None:
    assert pc.gate().busy_reason() == expected


def test_must_yield_ignores_own_load() -> None:
    assert Pc(_card(free=600, load=90)).gate().must_yield() is None


@pytest.mark.parametrize(("free", "expected"), [(511, gate.NO_ROOM), (512, None)])
def test_must_yield_floor(free: int, expected: str | None) -> None:
    assert Pc(_card(free=free)).gate().must_yield() == expected


def test_must_yield_survives_one_failed_reading() -> None:
    assert Pc(None).gate().must_yield() is None


@pytest.mark.parametrize(("load", "expected"), [(39.9, None), (40.0, gate.BUSY)])
def test_busy_percent_is_respected(load: float, expected: str | None) -> None:
    assert Pc(_card(load=load)).gate(busy_percent=40).busy_reason() == expected


def test_on_battery_does_not_read_the_card() -> None:
    def read_card() -> CardReading:
        raise AssertionError("the card was read on battery")

    checks = Gate(
        NEED,
        busy_percent=15,
        read_card=read_card,
        full_screen=lambda: False,
        on_battery=lambda: True,
    )

    assert checks.may_start() == gate.ON_BATTERY


def test_unplugging_finishes_the_job_only() -> None:
    checks = Pc(_card(), battery=True).gate()

    assert checks.must_yield() is None
    assert checks.may_continue() == gate.ON_BATTERY
