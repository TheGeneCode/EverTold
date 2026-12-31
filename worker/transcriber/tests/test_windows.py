from __future__ import annotations

import ctypes
import sys
from typing import Any

import pytest

from evertold_transcriber import windows


def test_windows_readings_off_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")

    assert windows.read_card() is None
    assert windows.full_screen_program() is False
    assert windows.on_battery() is False
    windows.lower_priority()


class Nvml:
    """A stand-in for nvml.dll: each call fills the structure passed by reference."""

    def __init__(self) -> None:
        self.inits = 0
        self.shutdowns = 0
        self.max_clock = 2000
        self.memory_code = 0

    def nvmlInit_v2(self) -> int:
        self.inits += 1
        return 0

    def nvmlShutdown(self) -> int:
        self.shutdowns += 1
        return 0

    def nvmlDeviceGetHandleByIndex_v2(self, index: int, handle: Any) -> int:
        return 0

    def nvmlDeviceGetMemoryInfo(self, handle: Any, out: Any) -> int:
        out._obj.total, out._obj.free = 8192 * 1024 * 1024, 6000 * 1024 * 1024
        return self.memory_code

    def nvmlDeviceGetUtilizationRates(self, handle: Any, out: Any) -> int:
        out._obj.gpu = 80
        return 0

    def nvmlDeviceGetClockInfo(self, handle: Any, domain: int, out: Any) -> int:
        out._obj.value = 500
        return 0

    def nvmlDeviceGetMaxClockInfo(self, handle: Any, domain: int, out: Any) -> int:
        out._obj.value = self.max_clock
        return 0


@pytest.fixture
def nvml(monkeypatch: pytest.MonkeyPatch) -> Nvml:
    library = Nvml()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", lambda _: library, raising=False)
    monkeypatch.setattr(windows, "_nvml", None)
    return library


def test_read_card_scales_load_by_clock_and_keeps_the_handle(nvml: Nvml) -> None:
    expected = windows.CardReading(free_mib=6000, total_mib=8192, load_percent=20.0)

    assert [windows.read_card(), windows.read_card()] == [expected] * 2
    assert nvml.inits == 1


@pytest.mark.parametrize(("attribute", "broken"), [("memory_code", 999), ("max_clock", 0)])
def test_read_card_failure_drops_the_handle(nvml: Nvml, attribute: str, broken: int) -> None:
    healthy = getattr(nvml, attribute)
    setattr(nvml, attribute, broken)
    assert windows.read_card() is None
    setattr(nvml, attribute, healthy)

    assert windows.read_card() is not None
    assert (nvml.inits, nvml.shutdowns) == (2, 1)
