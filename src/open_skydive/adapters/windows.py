import dataclasses
import logging
import os
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from functools import partial
from typing import Any

from dexter_adapter_windows import WindowsAdapter
from dexter_client import Rect, ScreenPoint
from pynput import keyboard
from PySide6.QtCore import QThread
from PySide6.QtGui import QGuiApplication, QWindow
from PySide6.QtQuick import QQuickWindow

from open_skydive.adapters import win32
from open_skydive.adapters.keys import (
    EscapePair,
    FocusError,
    HoldKey,
    InputMonitoringMissing,
    MainThreadCalls,
    PynputKey,
    ShortcutTap,
    parse_shortcut,
)
from open_skydive.adapters.panel_mouse import PanelMouse
from open_skydive.adapters.win_apps import best_name, default_browser, find_app
from open_skydive.adapters.win_cursor import SharedCursor
from open_skydive.adapters.win_elements import WindowElements
from open_skydive.adapters.win_mouse import MouseHook
from open_skydive.elements import Element, plain
from open_skydive.fast_path import BROWSER, SYSTEM_APPS

logger = logging.getLogger(__name__)

PANEL_MOUSE = partial(PanelMouse, make_tap=MouseHook)
FOCUS_WAIT_S = 2.0
FOCUS_POLL_S = 0.01
ELEMENTS_WAIT_S = 0.35
VIEW_MARGIN = 12
MIN_VIEW_SIDE = 200
SHELL_CLASSES = frozenset({"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"})
ELEVATED_TEXT = (
    "The window in front runs as administrator, and Windows blocks input from "
    "OpenSkydive to it. Switch to another window or do this step yourself."
)


def name_process(name: str) -> None:
    win32.shell32.SetCurrentProcessExplicitAppUserModelID(name)


PRESS_WAIT_S = 1.5
SCROLL_SENT_S = 0.02
"""Windows moves the cursor a little after it takes the input."""


class ActiveDisplayAdapter(WindowsAdapter):
    """Dexter works on the first display it is given. This puts the one in use first.

    Dexter ends its session when the user moves the mouse for a while during a batch. Here that
    counts only while the agent holds the cursor, so typing goes on while the user works elsewhere.
    """

    def __init__(self, target: Callable[[], int | None], cursor: SharedCursor) -> None:
        super().__init__()
        self.target = target
        self.cursor = cursor

    def watch_mouse(self, callback: Any, on_failure: Any) -> Any:
        return super().watch_mouse(
            lambda at: callback(at) if self.cursor.held else None, on_failure
        )

    def desktop(self) -> Any:
        desktop: Any = super().desktop()
        handle = self.target()
        bounds = None if handle is None else win32.window_bounds(handle)
        if bounds is None:
            return desktop
        read = desktop.layout
        x, y = (bounds[0] + bounds[2]) // 2, (bounds[1] + bounds[3]) // 2
        used = read().at_physical(x, y).index

        def active_first() -> Any:
            layout = read()
            ordered = sorted(layout.monitors, key=lambda monitor: monitor.index != used)
            return dataclasses.replace(layout, monitors=tuple(ordered))

        desktop.layout = active_first
        return desktop


class Windows:
    def __init__(
        self,
        *,
        listener_factory: Callable[..., Any] = keyboard.Listener,
        clock: Callable[[], float] = time.monotonic,
        panel_mouse_factory: Callable[[QQuickWindow, int], Any] = PANEL_MOUSE,
    ) -> None:
        win32.user32.SetProcessDpiAwarenessContext(win32.DPI_PER_MONITOR_V2)
        self.own_pid = os.getpid()
        self.target: int | None = None
        self.shared_cursor = SharedCursor()
        self.adapter = ActiveDisplayAdapter(self.current_target, self.shared_cursor)
        self.elements = WindowElements()
        self.pressed: Element | None = None
        self.listener_factory = listener_factory
        self.clock = clock
        self.panel_mouse_factory = panel_mouse_factory
        self.panel_mouse: Any = None
        self.listener: Any = None
        self.calls: MainThreadCalls | None = None
        self.watcher = win32.WINEVENTPROC(self.note_foreground)
        self.watch: int | None = None
        self.closed = False

    def start(
        self,
        shortcut: str,
        toggle: Callable[[], None],
        stop: Callable[[], None],
        panel: QQuickWindow,
        panel_mouse_failed: Callable[[str], None],
        hold: tuple[Callable[[], None], Callable[[], None]] | None = None,
    ) -> None:
        if self.closed or self.calls is not None:
            raise RuntimeError("The Windows integration starts once.")
        shortcut_key = parse_shortcut(shortcut)
        self.calls = calls = MainThreadCalls()
        self.remember_target()
        self.watch = win32.user32.SetWinEventHook(
            win32.EVENT_SYSTEM_FOREGROUND,
            win32.EVENT_SYSTEM_FOREGROUND,
            None,
            self.watcher,
            0,
            0,
            win32.WINEVENT_OUTOFCONTEXT,
        )
        if hold is None:
            tap: Any = ShortcutTap(shortcut_key, partial(calls.post, toggle))
        else:
            pressed, released = hold
            tap = HoldKey(shortcut_key, partial(calls.post, pressed), partial(calls.post, released))
        escapes = EscapePair(self.clock, partial(calls.post, stop))
        self.listener = self.listener_factory(
            on_press=partial(self.route, tap.press, escapes.press),
            on_release=partial(self.route, tap.release, escapes.release),
        )
        self.listener.start()
        self.listener.wait()
        if not self.listener.is_alive():
            raise InputMonitoringMissing("Windows refused the keyboard hook for the shortcut.")
        self.panel_mouse = self.panel_mouse_factory(panel, self.own_pid)
        self.panel_mouse.failed.connect(panel_mouse_failed)
        self.panel_mouse.start()

    @staticmethod
    def route(
        shortcut: Callable[[PynputKey], None],
        escape: Callable[[PynputKey], None],
        key: PynputKey,
        injected: bool,  # noqa: FBT001
    ) -> None:
        """The agent's own key presses must not toggle listening or stop the agent."""
        if not injected:
            shortcut(key)
            escape(key)

    def place(self, panel: QWindow, notices: QWindow) -> None:
        area = QGuiApplication.primaryScreen().availableGeometry()
        panel.setPosition(area.x() + (area.width() - panel.width()) // 2, area.y())
        notices.setPosition(area.x() + area.width() - notices.width(), area.y())

    def hide_from_capture(self, window: QWindow) -> None:
        if not win32.user32.SetWindowDisplayAffinity(
            int(window.winId()), win32.WDA_EXCLUDEFROMCAPTURE
        ):
            raise win32.last_error("SetWindowDisplayAffinity")

    def restore_focus(self) -> None:
        if not QThread.isMainThread():
            raise RuntimeError("Focus changes run on the main thread.")
        handle = self.current_target()
        if handle is None:
            raise FocusError("No application was in front before the panel was used.")
        self.bring_forward(handle)

    def bring_forward(self, handle: int) -> None:
        if win32.user32.IsIconic(handle):
            win32.user32.ShowWindow(handle, win32.SW_RESTORE)
        deadline = time.monotonic() + FOCUS_WAIT_S
        while win32.user32.GetForegroundWindow() != handle:
            if time.monotonic() >= deadline or not win32.user32.IsWindow(handle):
                raise FocusError(
                    "The window that was in front did not come forward, so typing would go "
                    "to another window."
                )
            self.activate(handle)
            time.sleep(FOCUS_POLL_S)

    @staticmethod
    def activate(handle: int) -> None:
        """Windows lets a thread change the front window while it shares that window's input."""
        ours = win32.kernel32.GetCurrentThreadId()
        front = win32.user32.GetForegroundWindow()
        theirs = win32.user32.GetWindowThreadProcessId(front, None) if front else 0
        attached = theirs not in (0, ours) and win32.user32.AttachThreadInput(theirs, ours, True)
        try:
            win32.user32.BringWindowToTop(handle)
            win32.user32.SetForegroundWindow(handle)
        finally:
            if attached:
                win32.user32.AttachThreadInput(theirs, ours, False)

    def cursor(self) -> tuple[float, float]:
        point = self.adapter.desktop().position()
        return point.x, point.y

    def close(self) -> None:
        self.closed = True
        if self.calls is not None:
            self.calls.closed = True
        if self.watch:
            win32.user32.UnhookWinEvent(self.watch)
            self.watch = None
        if self.listener is not None:
            self.listener.stop()
            self.listener = None
        if self.panel_mouse is not None:
            self.panel_mouse.close()
            self.panel_mouse = None
        self.elements.close()

    def request_permissions(self) -> list[str]:
        return []

    def note_foreground(self, _hook, _event, handle, *_rest) -> None:
        if handle:
            self.note_window(handle)

    def remember_target(self) -> None:
        handle = win32.user32.GetForegroundWindow()
        if handle:
            self.note_window(handle)

    def note_window(self, handle: int) -> None:
        if win32.owner_pid(handle) != self.own_pid and win32.class_of(handle) not in SHELL_CLASSES:
            self.target = handle

    def current_target(self) -> int | None:
        self.remember_target()
        if self.target is not None and win32.user32.IsWindow(self.target):
            return self.target
        return None

    def require_input_allowed(self) -> None:
        handle = win32.user32.GetForegroundWindow()
        if handle and win32.elevated(handle):
            raise FocusError(ELEVATED_TEXT)

    def borrowed_cursor(self) -> AbstractContextManager[None]:
        return self.shared_cursor.borrowed()

    def follow_cursor(self, show: Callable[[int, int], None]) -> None:
        """Tells `show` where the agent acts, in the points Qt places windows by."""
        self.shared_cursor.acted.connect(lambda x, y: show(*win32.to_points(x, y)))

    def input_desktop(self) -> Any:
        return self.adapter.desktop()

    def open_app(self, name: str) -> bool:
        """Starts a system application or a Start menu entry. Spoken text is never a command."""
        if name == BROWSER:
            target = default_browser()
        else:
            target = name if name in SYSTEM_APPS else find_app(name)
        if target is None:
            return False
        os.startfile(target)
        return True

    def switch_to(self, name: str) -> bool:
        names: dict[str, str] = {}
        for window in self.adapter.desktop().list_windows():
            names.setdefault(plain(window.owner), str(window.id))
            names.setdefault(plain(window.title), str(window.id))
            names.setdefault(plain(window.title.rsplit(" - ", 1)[-1]), str(window.id))
        handle = best_name(name, names)
        if handle is None:
            return False
        self.bring_forward(int(handle))
        return True

    def scroll(self, notches: int) -> None:
        """Scrolls under the pointer, or in the middle of the front window when it is elsewhere."""
        desktop = self.adapter.desktop()
        at = desktop.position()
        handle = self.current_target()
        bounds = None if handle is None else win32.window_bounds(handle)
        if bounds is not None:
            left, top, right, bottom = bounds
            if not (left <= at.x <= right and top <= at.y <= bottom):
                at = ScreenPoint((left + right) // 2, (top + bottom) // 2)
        desktop.pointer.scroll(at, notches * desktop.pointer.lines_per_notch())
        time.sleep(SCROLL_SENT_S)

    def read_elements(self) -> tuple[Element, ...]:
        return self.elements.read(ELEMENTS_WAIT_S)

    def press(self, element: Element) -> bool:
        """Presses a control without the cursor. A second try in a row is left to a real click."""
        if element == self.pressed:
            self.pressed = None
            return False
        if not self.elements.press(element, PRESS_WAIT_S):
            return False
        self.pressed = element
        self.shared_cursor.acted.emit(*win32.to_physical(element.x, element.y))
        return True

    def front_display(self) -> Rect:
        return self.adapter.desktop().display_rects()[0]

    def front_view(self, display: Rect) -> Rect:
        """The window in front with a margin, or the whole display when there is none on it."""
        handle = win32.user32.GetForegroundWindow()
        if not handle or win32.class_of(handle) in SHELL_CLASSES:
            return display
        bounds = win32.window_bounds(handle)
        if bounds is None:
            return display
        left = max(bounds[0] - VIEW_MARGIN, display.x)
        top = max(bounds[1] - VIEW_MARGIN, display.y)
        right = min(bounds[2] + VIEW_MARGIN, display.x + display.w)
        bottom = min(bounds[3] + VIEW_MARGIN, display.y + display.h)
        if right - left < MIN_VIEW_SIDE or bottom - top < MIN_VIEW_SIDE:
            return display
        return Rect(left, top, right - left, bottom - top)
