"""Gives the agent a cursor of its own.

Windows has one real cursor and input always goes through it. The agent borrows it for the moment of
a click and puts it back where the user had it, plus whatever the user moved meanwhile. What the
user sees is a second cursor that the agent moves.
"""

import ctypes
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from ctypes import wintypes

from PySide6.QtCore import QObject, Signal

from open_skydive.adapters import win32

SETTLE_S = 0.04
"""Applications read the cursor while they handle a click, so it stays this long."""


class SharedCursor(QObject):
    """`acted` carries the place of the agent's last input, in physical pixels."""

    acted = Signal(int, int)

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.RLock()
        self.held = False

    @contextmanager
    def borrowed(self) -> Generator[None]:
        with self._lock:
            before = position()
            self.held = True
            try:
                yield
            finally:
                self.held = False
                left = position()
                if left != before:
                    self.acted.emit(*left)
                    time.sleep(SETTLE_S)
                    now = position()
                    win32.user32.SetCursorPos(
                        before[0] + now[0] - left[0], before[1] + now[1] - left[1]
                    )


def position() -> tuple[int, int]:
    point = wintypes.POINT()
    if not win32.user32.GetCursorPos(ctypes.byref(point)):
        raise win32.last_error("GetCursorPos")
    return point.x, point.y
