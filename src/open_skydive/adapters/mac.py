import logging
import os
import time
from collections.abc import Callable
from functools import partial
from typing import Any, Protocol

import AppKit as _AppKit
import Quartz as _Quartz
from dexter_adapter_mac import MacAdapter
from dexter_client import ensure_permissions
from pynput import keyboard
from PySide6.QtCore import QCoreApplication, QThread
from PySide6.QtGui import QGuiApplication, QWindow
from PySide6.QtQuick import QQuickWindow

from open_skydive.adapters.keys import (
    EscapePair,
    FocusError,
    InputMonitoringMissing,
    MainThreadCalls,
    PynputKey,
    ShortcutTap,
    parse_shortcut,
)
from open_skydive.adapters.mac_mouse import MouseTap
from open_skydive.adapters.panel_mouse import PanelMouse

AppKit: Any = _AppKit
Quartz: Any = _Quartz

logger = logging.getLogger(__name__)

FOCUS_WAIT_S = 2.0
FOCUS_POLL_S = 0.02
INPUT_MONITORING = "Input Monitoring"
MONITORING_TEXT = (
    "Input Monitoring is missing, so the shortcut and the double Escape cannot work. "
    "Turn it on for this program in System Settings, Privacy and Security, "
    "then start the app again."
)
LISTENER_SETTLE_S = 0.2

ListenerFactory = Callable[..., Any]
PanelMouseFactory = Callable[[QQuickWindow, int], Any]


PANEL_MOUSE: PanelMouseFactory = partial(PanelMouse, make_tap=MouseTap)
MICROPHONE_REASON = "OpenSkydive listens to your voice to hear the task you ask it to do."


def name_process(name: str) -> None:
    info = AppKit.NSBundle.mainBundle().infoDictionary()
    info["CFBundleName"] = name
    info["NSMicrophoneUsageDescription"] = MICROPHONE_REASON
    AppKit.NSProcessInfo.processInfo().setProcessName_(name)


class InputMonitoring(Protocol):
    def granted(self) -> bool: ...

    def request(self) -> None: ...


class QuartzInputMonitoring:
    def granted(self) -> bool:
        return bool(Quartz.CGPreflightListenEventAccess())

    def request(self) -> None:
        Quartz.CGRequestListenEventAccess()


class Workspace(Protocol):
    def frontmost(self) -> Any: ...

    def activate(self, application: Any) -> bool: ...

    def observe_activations(self, callback: Callable[[Any], None]) -> Any: ...

    def stop_observing(self, token: Any) -> None: ...


class AppKitWorkspace:
    def frontmost(self) -> Any:
        return AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()

    def activate(self, application: Any) -> bool:
        return bool(application.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps))

    def observe_activations(self, callback: Callable[[Any], None]) -> Any:
        def received(notification: Any) -> None:
            callback(notification.userInfo()[AppKit.NSWorkspaceApplicationKey])

        return (
            AppKit.NSWorkspace.sharedWorkspace()
            .notificationCenter()
            .addObserverForName_object_queue_usingBlock_(
                AppKit.NSWorkspaceDidActivateApplicationNotification, None, None, received
            )
        )

    def stop_observing(self, token: Any) -> None:
        AppKit.NSWorkspace.sharedWorkspace().notificationCenter().removeObserver_(token)


class Mac:
    def __init__(
        self,
        *,
        adapter: MacAdapter | None = None,
        listener_factory: ListenerFactory = keyboard.Listener,
        clock: Callable[[], float] = time.monotonic,
        workspace: Workspace | None = None,
        input_monitoring: InputMonitoring | None = None,
        own_pid: int | None = None,
        panel_mouse_factory: PanelMouseFactory = PANEL_MOUSE,
    ) -> None:
        self.own_pid = os.getpid() if own_pid is None else own_pid
        self.adapter = MacAdapter(hidden_app_pid=self.own_pid) if adapter is None else adapter
        self.listener_factory = listener_factory
        self.clock = clock
        self.workspace = AppKitWorkspace() if workspace is None else workspace
        self.input_monitoring = (
            QuartzInputMonitoring() if input_monitoring is None else input_monitoring
        )
        self.panel_mouse_factory = panel_mouse_factory
        self.panel_mouse: Any = None
        self.activation_observer: Any = None
        self.target: Any = None
        self.listener: Any = None
        self.calls: MainThreadCalls | None = None
        self.started = False
        self.closed = False

    def start(
        self,
        shortcut: str,
        toggle: Callable[[], None],
        stop: Callable[[], None],
        panel: QQuickWindow,
        panel_mouse_failed: Callable[[str], None],
    ) -> None:
        if self.closed:
            raise RuntimeError("The Mac integration is closed.")
        if self.started:
            raise RuntimeError("The Mac integration already started.")
        shortcut_key = parse_shortcut(shortcut)
        with self.adapter.permissions() as permissions:
            ensure_permissions(permissions)
        self.require_input_monitoring()
        self.started = True
        self.remember_target()
        self.activation_observer = self.workspace.observe_activations(self.note_activation)
        calls = MainThreadCalls()
        self.calls = calls
        tap = ShortcutTap(shortcut_key, lambda: self.post_logged("shortcut tap", calls, toggle))
        escapes = EscapePair(self.clock, lambda: self.post_logged("double escape", calls, stop))
        self.listener = self.listener_factory(
            on_press=lambda key: self.route_press(key, tap, escapes),
            on_release=lambda key: self.route_release(key, tap, escapes),
        )
        self.listener.start()
        self.require_listening()
        self.panel_mouse = self.panel_mouse_factory(panel, self.own_pid)
        self.panel_mouse.failed.connect(panel_mouse_failed)
        self.panel_mouse.start()

    def place(self, panel: QWindow, notices: QWindow) -> None:
        area = QGuiApplication.primaryScreen().availableGeometry()
        panel.setPosition(area.x() + (area.width() - panel.width()) // 2, area.y())
        notices.setPosition(area.x() + area.width() - notices.width(), area.y())

    def restore_focus(self) -> None:
        if not QThread.isMainThread():
            raise RuntimeError("AppKit calls run on the main thread.")
        if self.target is None:
            self.remember_target()
        if self.target is None:
            raise FocusError("No application was in front before the panel was used.")
        if not self.workspace.activate(self.target):
            raise FocusError("The application that was in front did not come forward.")
        self.require_in_front(self.target)
        logger.info("focus restored to pid %d", self.target.processIdentifier())

    def require_in_front(self, application: Any) -> None:
        deadline = time.monotonic() + FOCUS_WAIT_S
        while True:
            front = self.workspace.frontmost()
            if front is not None and front.processIdentifier() == application.processIdentifier():
                return
            if time.monotonic() >= deadline:
                raise FocusError(
                    f"The application with pid {application.processIdentifier()} did not "
                    "reach the front, so typing would go to another application."
                )
            QCoreApplication.processEvents()
            time.sleep(FOCUS_POLL_S)

    def cursor(self) -> tuple[float, float]:
        if not QThread.isMainThread():
            raise RuntimeError("AppKit calls run on the main thread.")
        location = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        return location.x, location.y

    def close(self) -> None:
        self.closed = True
        if self.calls is not None:
            self.calls.closed = True
        if self.activation_observer is not None:
            self.workspace.stop_observing(self.activation_observer)
            self.activation_observer = None
        if self.listener is not None:
            self.listener.stop()
            self.listener = None
        if self.panel_mouse is not None:
            self.panel_mouse.close()
            self.panel_mouse = None

    def request_permissions(self) -> list[str]:
        with self.adapter.permissions() as permissions:
            missing = list(permissions.missing())
            for permission in missing:
                permissions.request(permission)
        names = [permission.value for permission in missing]
        if not self.input_monitoring.granted():
            self.input_monitoring.request()
            names.append(INPUT_MONITORING)
        return names

    def require_input_monitoring(self) -> None:
        if self.input_monitoring.granted():
            return
        self.input_monitoring.request()
        raise InputMonitoringMissing(MONITORING_TEXT)

    def require_listening(self) -> None:
        self.listener.wait()
        self.listener.join(LISTENER_SETTLE_S)
        if not self.listener.is_alive():
            self.close()
            raise InputMonitoringMissing(MONITORING_TEXT)

    def note_activation(self, application: Any) -> None:
        if application.processIdentifier() != self.own_pid:
            self.target = application
            logger.info("target is now pid %d", application.processIdentifier())

    def route_press(self, key: PynputKey, tap: ShortcutTap, escapes: EscapePair) -> None:
        tap.press(key)
        escapes.press(key)

    def route_release(self, key: PynputKey, tap: ShortcutTap, escapes: EscapePair) -> None:
        tap.release(key)
        escapes.release(key)

    def post_logged(self, name: str, calls: MainThreadCalls, callback: Callable[[], None]) -> None:
        logger.info("%s received", name)
        self.post(calls, callback)

    def post(self, calls: MainThreadCalls, callback: Callable[[], None]) -> None:
        def run() -> None:
            self.remember_target()
            callback()

        calls.post(run)

    def remember_target(self) -> None:
        front = self.workspace.frontmost()
        if front is not None and front.processIdentifier() != self.own_pid:
            self.target = front
            logger.info("target is now pid %d", front.processIdentifier())
