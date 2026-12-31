"""What the home PC is doing: the graphics card, a full-screen program, the power source.

Every function answers "nothing known" off Windows and when the call fails.
"""

from __future__ import annotations

import ctypes
import sys
from contextlib import suppress
from dataclasses import dataclass

#: NVML's clock domain for the streaming multiprocessors.
_CLOCK_SM = 1
#: QUERY_USER_NOTIFICATION_STATE: full-screen program, Direct3D full screen, presentation.
_FULL_SCREEN_STATES = frozenset({2, 3, 4})
_AC_OFFLINE = 0
_BELOW_NORMAL_PRIORITY = 0x4000
_MIB = 1024 * 1024


@dataclass(frozen=True)
class CardReading:
    free_mib: int
    total_mib: int
    load_percent: float  # utilisation x current clock / highest clock


class _Memory(ctypes.Structure):
    _fields_ = [
        ("total", ctypes.c_ulonglong),
        ("free", ctypes.c_ulonglong),
        ("used", ctypes.c_ulonglong),
    ]


class _Utilization(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class _PowerStatus(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.c_uint32),
        ("BatteryFullLifeTime", ctypes.c_uint32),
    ]


#: (library, device handle), kept between readings: initialising NVML each time is slow.
_nvml: tuple[ctypes.CDLL, ctypes.c_void_p] | None = None


class _NvmlError(Exception):
    pass


def _check(code: int) -> None:
    if code != 0:
        raise _NvmlError(code)


def _open_card() -> tuple[ctypes.CDLL, ctypes.c_void_p]:
    global _nvml
    if _nvml is None:
        library = ctypes.WinDLL("nvml.dll")
        _check(library.nvmlInit_v2())
        handle = ctypes.c_void_p()
        _check(library.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(handle)))
        _nvml = (library, handle)
    return _nvml


def _drop_card() -> None:
    """Forget the cached handle, so the next reading starts NVML afresh (a driver update
    needs that). NVML counts its inits, so without the shutdown the next one does nothing."""
    global _nvml
    if _nvml is not None:
        library, _ = _nvml
        _nvml = None
        with suppress(OSError):
            library.nvmlShutdown()


def read_card() -> CardReading | None:
    """The first NVIDIA card's memory and load, or None when it cannot be read."""
    if sys.platform != "win32":
        return None
    try:
        library, handle = _open_card()
        memory, utilization = _Memory(), _Utilization()
        clock, max_clock = ctypes.c_uint(), ctypes.c_uint()
        _check(library.nvmlDeviceGetMemoryInfo(handle, ctypes.byref(memory)))
        _check(library.nvmlDeviceGetUtilizationRates(handle, ctypes.byref(utilization)))
        _check(library.nvmlDeviceGetClockInfo(handle, _CLOCK_SM, ctypes.byref(clock)))
        _check(library.nvmlDeviceGetMaxClockInfo(handle, _CLOCK_SM, ctypes.byref(max_clock)))
    except (OSError, _NvmlError):
        _drop_card()
        return None
    if max_clock.value == 0:
        _drop_card()
        return None
    return CardReading(
        free_mib=memory.free // _MIB,
        total_mib=memory.total // _MIB,
        load_percent=utilization.gpu * clock.value / max_clock.value,
    )


def full_screen_program() -> bool:
    """True while a game, a full-screen video or a presentation has the screen."""
    if sys.platform != "win32":
        return False
    state = ctypes.c_int()
    try:
        failed = ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
    except OSError:
        return False
    return not failed and state.value in _FULL_SCREEN_STATES


def on_battery() -> bool:
    """True only when Windows says mains power is off; "unknown" counts as mains."""
    if sys.platform != "win32":
        return False
    status = _PowerStatus()
    try:
        ok = ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status))
    except OSError:
        return False
    return bool(ok) and status.ACLineStatus == _AC_OFFLINE


def lower_priority() -> None:
    """Run this process below normal priority, so the person at the PC comes first."""
    if sys.platform != "win32":
        return
    # A private handle to the library: the types set here stay out of other callers' way.
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p  # else the handle is cut on 64-bit
    kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), _BELOW_NORMAL_PRIORITY)
