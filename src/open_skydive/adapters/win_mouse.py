import ctypes
import logging
import threading
import time
from collections.abc import Callable
from ctypes import wintypes

from PySide6.QtCore import Qt

from open_skydive.adapters import win32
from open_skydive.adapters.panel_mouse import (
    ClickRouter,
    MouseButton,
    MouseInput,
    MouseKind,
    Route,
    ShapeBoard,
)

logger = logging.getLogger(__name__)

DEXTER_MARKER = 0x44585452
HOOK_START_S = 5.0
HOOK_STOP_S = 2.0
DOUBLE_CLICK_POINTS = 4
MAX_CLICKS = 2
BUTTON_MESSAGES = {
    win32.WM_LBUTTONDOWN: (MouseKind.PRESS, MouseButton.LEFT),
    win32.WM_LBUTTONUP: (MouseKind.RELEASE, MouseButton.LEFT),
    win32.WM_RBUTTONDOWN: (MouseKind.PRESS, MouseButton.RIGHT),
    win32.WM_RBUTTONUP: (MouseKind.RELEASE, MouseButton.RIGHT),
    win32.WM_MBUTTONDOWN: (MouseKind.PRESS, MouseButton.OTHER),
    win32.WM_MBUTTONUP: (MouseKind.RELEASE, MouseButton.OTHER),
}
MODIFIERS = {
    win32.VK_SHIFT: Qt.KeyboardModifier.ShiftModifier,
    win32.VK_CONTROL: Qt.KeyboardModifier.ControlModifier,
    win32.VK_MENU: Qt.KeyboardModifier.AltModifier,
}


def held_modifiers() -> Qt.KeyboardModifier:
    held = Qt.KeyboardModifier.NoModifier
    for key, modifier in MODIFIERS.items():
        if win32.user32.GetAsyncKeyState(key) & win32.KEY_DOWN:
            held |= modifier
    return held


class MouseReader:
    """Turns low level hook messages into panel input. The hook reports no double clicks."""

    def __init__(self) -> None:
        self.down: set[MouseButton] = set()
        self.clicks = 0
        self.last_press: tuple[MouseButton, float, int, int] | None = None

    def read(self, message: int, data: win32.MSLLHOOKSTRUCT) -> MouseInput | None:
        agent = data.dwExtraInfo == DEXTER_MARKER
        x, y = win32.to_points(data.pt.x, data.pt.y)
        if message == win32.WM_MOUSEMOVE:
            kind = MouseKind.DRAG if self.down and not agent else MouseKind.MOVE
            button = next(iter(self.down)) if kind is MouseKind.DRAG else None
            return MouseInput(kind, x, y, agent, button, 1, held_modifiers())
        if message not in BUTTON_MESSAGES:
            return None
        kind, button = BUTTON_MESSAGES[message]
        if agent:
            return MouseInput(kind, x, y, agent, button)
        if kind is MouseKind.PRESS:
            self.down.add(button)
            self.count_click(button, data.time, x, y)
        else:
            self.down.discard(button)
        return MouseInput(kind, x, y, agent, button, self.clicks, held_modifiers())

    def count_click(self, button: MouseButton, at_ms: int, x: int, y: int) -> None:
        last, self.last_press = self.last_press, (button, at_ms, x, y)
        again = (
            last is not None
            and last[0] is button
            and at_ms - last[1] <= win32.user32.GetDoubleClickTime()
            and abs(x - last[2]) <= DOUBLE_CLICK_POINTS
            and abs(y - last[3]) <= DOUBLE_CLICK_POINTS
        )
        self.clicks = self.clicks % MAX_CLICKS + 1 if again else 1


class MouseHook:
    def __init__(
        self,
        own_pid: int,
        board: ShapeBoard,
        deliver: Callable[[MouseInput, Route], None],
        fail: Callable[[Exception], None],
    ) -> None:
        self.board = board
        self.deliver = deliver
        self.fail = fail
        self.reader = MouseReader()
        self.router = ClickRouter()
        self.callback = win32.HOOKPROC(self.seen)
        self.ready = threading.Event()
        self.hook: int | None = None
        self.error: OSError | None = None
        self.thread_id: int | None = None
        self.failed = False
        self.slowest_s = 0.0
        self.thread = threading.Thread(target=self.run, name="panel-mouse", daemon=True)

    def start(self) -> None:
        self.thread.start()
        if not self.ready.wait(HOOK_START_S):
            raise RuntimeError("the panel mouse hook did not start")
        if self.error is not None:
            raise self.error

    def stop(self) -> None:
        if self.thread_id is not None:
            win32.user32.PostThreadMessageW(self.thread_id, win32.WM_QUIT, 0, 0)
            self.thread.join(HOOK_STOP_S)

    def run(self) -> None:
        message = wintypes.MSG()
        win32.user32.PeekMessageW(ctypes.byref(message), None, 0, 0, win32.PM_NOREMOVE)
        self.thread_id = threading.get_native_id()
        hook = win32.user32.SetWindowsHookExW(
            win32.WH_MOUSE_LL, self.callback, win32.kernel32.GetModuleHandleW(None), 0
        )
        if not hook:
            self.error = win32.last_error("SetWindowsHookExW")
        self.ready.set()
        if not hook:
            return
        try:
            while win32.user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                pass
        finally:
            win32.user32.UnhookWindowsHookEx(hook)

    def seen(self, code: int, message: int, data: int) -> int:
        if code == win32.HC_ACTION and self.take(message, data):
            return 1
        return win32.user32.CallNextHookEx(None, code, message, data)

    def take(self, message: int, data: int) -> bool:
        """Says whether the panel keeps the event. The cursor itself always moves on."""
        began = time.perf_counter()
        try:
            event = ctypes.cast(data, ctypes.POINTER(win32.MSLLHOOKSTRUCT)).contents
            mouse = self.reader.read(message, event)
            if mouse is None:
                return False
            route = self.router.route(mouse, self.board.current())
            if route is not Route.PASS:
                self.deliver(mouse, route)
            return route is Route.TAKE and mouse.kind is not MouseKind.DRAG
        except Exception as error:  # noqa: BLE001
            if not self.failed:
                self.failed = True
                self.fail(error)
            return False
        finally:
            self.slowest_s = max(self.slowest_s, time.perf_counter() - began)
