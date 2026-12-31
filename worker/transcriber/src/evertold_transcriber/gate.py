"""May the worker use the graphics card now?

The PC belongs to someone who uses it, so the worker waits for a quiet card with room, and gives
way when a game appears. The reasons are constants: the loop logs a hold reason only when it
changes.
"""

from __future__ import annotations

from collections.abc import Callable

from evertold_transcriber import windows
from evertold_transcriber.windows import CardReading

ON_BATTERY = "the PC is running on battery"
FULL_SCREEN = "a full-screen program is running"
BUSY = "the graphics card is busy"
NO_ROOM = "too little graphics memory is free"
UNREADABLE = "the graphics card cannot be read"
SETTLING = "waiting for the PC to stay quiet for a moment"

_FLOOR_MIB = 512  # below this during a job, someone else has started to need memory
_QUIET_CHECKS = 4  # about two minutes at the default 30 s between checks


class Gate:
    def __init__(
        self,
        need_mib: int,
        *,
        busy_percent: float,
        read_card: Callable[[], CardReading | None] = windows.read_card,
        full_screen: Callable[[], bool] = windows.full_screen_program,
        on_battery: Callable[[], bool] = windows.on_battery,
    ) -> None:
        self._need_mib = need_mib
        self._busy_percent = busy_percent
        self._read_card = read_card
        self._full_screen = full_screen
        self._on_battery = on_battery
        self._quiet = 0  # quiet checks in a row

    def busy_reason(self) -> str | None:
        """Why the PC is not free at this moment, or None."""
        # Before the card: reading it may keep a laptop's second graphics chip awake.
        if self._on_battery():
            return ON_BATTERY
        if self._full_screen():
            return FULL_SCREEN
        card = self._read_card()
        if card is None:
            return UNREADABLE
        if card.free_mib < self._need_mib:
            return NO_ROOM
        if card.load_percent >= self._busy_percent:
            return BUSY
        return None

    def may_start(self) -> str | None:
        """Why the model must not be loaded yet, or None after enough quiet checks in a row."""
        reason = self.busy_reason()
        if reason is not None:
            self._quiet = 0
            return reason
        self._quiet += 1
        return SETTLING if self._quiet < _QUIET_CHECKS else None

    def must_yield(self) -> str | None:
        """Why the loaded model must go now, or None. Load and `need_mib` say nothing here: the
        worker's own model causes both. Battery is no reason either: stopping would spend an
        attempt to save a few minutes."""
        reason = None
        if self._full_screen():
            reason = FULL_SCREEN
        else:
            card = self._read_card()
            # An unreadable card is not a reason: do not stop a job over one failed reading.
            if card is not None and card.free_mib < _FLOOR_MIB:
                reason = NO_ROOM
        if reason is not None:
            self._quiet = 0
        return reason

    def may_continue(self) -> str | None:
        """Between two jobs, model still loaded: why not to claim the next one, or None."""
        if self._on_battery():
            return ON_BATTERY
        return self.must_yield()
