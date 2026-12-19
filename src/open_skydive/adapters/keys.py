from collections.abc import Callable
from typing import Any

from pynput import keyboard
from PySide6.QtCore import QObject, Signal, Slot

STOP_WINDOW_S = 1.0

PynputKey = keyboard.Key | keyboard.KeyCode | None


class FocusError(RuntimeError):
    pass


class InputMonitoringMissing(RuntimeError):
    pass


class MainThreadCalls(QObject):
    requested = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.requested.connect(self.run)
        self.closed = False

    def post(self, call: Callable[[], None]) -> None:
        self.requested.emit(call)

    @Slot(object)
    def run(self, call: Callable[[], None]) -> None:
        if not self.closed:
            call()


def parse_shortcut(shortcut: str) -> Any:
    name = shortcut.removeprefix("<").removesuffix(">")
    if name not in keyboard.Key.__members__:
        raise ValueError(
            f"The shortcut {shortcut!r} is not a pynput key name. Use a name such as alt_r."
        )
    return keyboard.Key[name].value


def raw_key(key: PynputKey) -> Any:
    return key.value if isinstance(key, keyboard.Key) else key


class ShortcutTap:
    def __init__(self, shortcut_key: Any, tapped: Callable[[], None]) -> None:
        self.shortcut_key = shortcut_key
        self.tapped = tapped
        self.armed = False

    def press(self, key: PynputKey) -> None:
        self.armed = raw_key(key) == self.shortcut_key

    def release(self, key: PynputKey) -> None:
        if raw_key(key) != self.shortcut_key:
            return
        armed, self.armed = self.armed, False
        if armed:
            self.tapped()


class EscapePair:
    def __init__(self, clock: Callable[[], float], fired: Callable[[], None]) -> None:
        self.clock = clock
        self.fired = fired
        self.down = False
        self.first_press_at: float | None = None

    def press(self, key: PynputKey) -> None:
        if key != keyboard.Key.esc or self.down:
            return
        self.down = True
        now = self.clock()
        if self.first_press_at is not None and now - self.first_press_at <= STOP_WINDOW_S:
            self.first_press_at = None
            self.fired()
        else:
            self.first_press_at = now

    def release(self, key: PynputKey) -> None:
        if key == keyboard.Key.esc:
            self.down = False


class HoldKey:
    """Listens while the key is down. Key repeat sends more presses, and only the first counts."""

    def __init__(self, key: Any, pressed: Callable[[], None], released: Callable[[], None]) -> None:
        self.key = key
        self.pressed = pressed
        self.released = released
        self.down = False

    def press(self, key: PynputKey) -> None:
        if raw_key(key) == self.key and not self.down:
            self.down = True
            self.pressed()

    def release(self, key: PynputKey) -> None:
        if raw_key(key) == self.key and self.down:
            self.down = False
            self.released()
