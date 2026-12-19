import logging
import threading
from collections.abc import Callable
from functools import reduce
from typing import Any

import Quartz as _Quartz
from PySide6.QtCore import Qt

from open_skydive.adapters.panel_mouse import (
    ClickRouter,
    MouseButton,
    MouseInput,
    MouseKind,
    Route,
    ShapeBoard,
)

Quartz: Any = _Quartz

logger = logging.getLogger(__name__)

TAP_START_S = 2.0
TAP_STOP_S = 2.0

TAP_DISABLED_EVENTS = (
    Quartz.kCGEventTapDisabledByTimeout,
    Quartz.kCGEventTapDisabledByUserInput,
)
MOUSE_KINDS = {
    Quartz.kCGEventMouseMoved: (MouseKind.MOVE, None),
    Quartz.kCGEventLeftMouseDown: (MouseKind.PRESS, MouseButton.LEFT),
    Quartz.kCGEventLeftMouseDragged: (MouseKind.DRAG, MouseButton.LEFT),
    Quartz.kCGEventLeftMouseUp: (MouseKind.RELEASE, MouseButton.LEFT),
    Quartz.kCGEventRightMouseDown: (MouseKind.PRESS, MouseButton.RIGHT),
    Quartz.kCGEventRightMouseDragged: (MouseKind.DRAG, MouseButton.RIGHT),
    Quartz.kCGEventRightMouseUp: (MouseKind.RELEASE, MouseButton.RIGHT),
    Quartz.kCGEventOtherMouseDown: (MouseKind.PRESS, MouseButton.OTHER),
    Quartz.kCGEventOtherMouseDragged: (MouseKind.DRAG, MouseButton.OTHER),
    Quartz.kCGEventOtherMouseUp: (MouseKind.RELEASE, MouseButton.OTHER),
}
MODIFIER_FLAGS = (
    (Quartz.kCGEventFlagMaskShift, Qt.KeyboardModifier.ShiftModifier),
    (Quartz.kCGEventFlagMaskCommand, Qt.KeyboardModifier.ControlModifier),
    (Quartz.kCGEventFlagMaskControl, Qt.KeyboardModifier.MetaModifier),
    (Quartz.kCGEventFlagMaskAlternate, Qt.KeyboardModifier.AltModifier),
)


def read_mouse_input(event_type: int, event: Any, own_pid: int) -> MouseInput:
    kind, button = MOUSE_KINDS[event_type]
    location = Quartz.CGEventGetLocation(event)
    source_pid = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGEventSourceUnixProcessID)
    flags = Quartz.CGEventGetFlags(event)
    modifiers = Qt.KeyboardModifier.NoModifier
    for mask, modifier in MODIFIER_FLAGS:
        if flags & mask:
            modifiers |= modifier
    return MouseInput(
        kind,
        location.x,
        location.y,
        source_pid == own_pid,
        button,
        int(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGMouseEventClickState)),
        modifiers,
    )


class MouseTap:
    def __init__(
        self,
        own_pid: int,
        board: ShapeBoard,
        deliver: Callable[[MouseInput, Route], None],
        on_failure: Callable[[Exception], None],
    ) -> None:
        self.own_pid = own_pid
        self.board = board
        self.deliver = deliver
        self.on_failure = on_failure
        self.router = ClickRouter()
        self.ready = threading.Event()
        self.lock = threading.Lock()
        self.tap: Any = None
        self.loop: Any = None
        self.stopped = False
        self.failed = False
        self.thread = threading.Thread(target=self.run, name="panel-mouse", daemon=True)

    def start(self) -> None:
        self.thread.start()
        if not self.ready.wait(TAP_START_S):
            raise RuntimeError(f"the panel mouse tap did not start within {TAP_START_S:g} s")
        if self.tap is None:
            raise RuntimeError(
                "macOS refused the event tap that gives the panel your clicks. "
                "Turn on Accessibility for this program in System Settings, Privacy and Security."
            )

    def run(self) -> None:
        mask = reduce(lambda bits, kind: bits | Quartz.CGEventMaskBit(kind), MOUSE_KINDS, 0)
        tap = Quartz.CGEventTapCreate(
            Quartz.kCGSessionEventTap,
            Quartz.kCGHeadInsertEventTap,
            Quartz.kCGEventTapOptionDefault,
            mask,
            self.seen,
            None,
        )
        if tap is None:
            self.ready.set()
            return
        loop = Quartz.CFRunLoopGetCurrent()
        Quartz.CFRunLoopAddSource(
            loop, Quartz.CFMachPortCreateRunLoopSource(None, tap, 0), Quartz.kCFRunLoopCommonModes
        )
        Quartz.CGEventTapEnable(tap, True)
        with self.lock:
            self.tap, self.loop = tap, loop
            stopped = self.stopped
        self.ready.set()
        if stopped:
            close_tap(tap, loop)
            return
        try:
            Quartz.CFRunLoopRun()
        except Exception as error:  # noqa: BLE001
            self.fail(error)
            return
        self.fail(RuntimeError("the panel mouse tap run loop ended"))

    def seen(self, proxy: Any, event_type: int, event: Any, refcon: Any) -> Any:
        if event_type in TAP_DISABLED_EVENTS:
            logger.warning("macOS disabled the panel mouse tap, so it is enabled again")
            Quartz.CGEventTapEnable(self.tap, True)
            return event
        try:
            mouse = read_mouse_input(event_type, event, self.own_pid)
            route = self.router.route(mouse, self.board.current())
        except Exception as error:  # noqa: BLE001
            self.fail(error)
            return event
        if route is not Route.PASS:
            self.deliver(mouse, route)
        return None if route is Route.TAKE else event

    def fail(self, error: Exception) -> None:
        with self.lock:
            if self.stopped or self.failed:
                return
            self.failed = True
        self.on_failure(error)

    def stop(self) -> None:
        with self.lock:
            if self.stopped:
                return
            self.stopped = True
            tap, loop = self.tap, self.loop
        if tap is not None:
            close_tap(tap, loop)
        if self.thread.is_alive():
            self.thread.join(TAP_STOP_S)
            if self.thread.is_alive():
                raise RuntimeError(f"the panel mouse tap did not stop within {TAP_STOP_S:g} s")


def close_tap(tap: Any, loop: Any) -> None:
    Quartz.CGEventTapEnable(tap, False)
    Quartz.CFMachPortInvalidate(tap)
    Quartz.CFRunLoopStop(loop)
