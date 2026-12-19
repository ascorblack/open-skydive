from pathlib import Path

import shiboken6
from PySide6.QtCore import Q_ARG, QMetaObject, QObject, QPoint, QUrl
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickWindow

QML_DIRECTORY = Path(__file__).resolve().parent


class Overlay(QObject):
    """A window the mouse passes through."""

    def __init__(self, file: str) -> None:
        super().__init__()
        self._engine = QQmlEngine(self)
        component = QQmlComponent(self._engine, QUrl.fromLocalFile(str(QML_DIRECTORY / file)))
        window = component.create()
        if not isinstance(window, QQuickWindow):
            raise RuntimeError(f"{file} failed to load: {component.errorString()}")
        QObject.setParent(window, self)
        self.window = window

    def close(self) -> None:
        self.window.hide()
        shiboken6.delete(self.window)


class Highlight(Overlay):
    """The agent's own cursor. It shows where the agent acts while the user keeps theirs."""

    def __init__(self) -> None:
        super().__init__("Highlight.qml")

    def show(self, x: int, y: int) -> None:
        self._call("moveTo", x, y)

    def press(self, x: int, y: int) -> None:
        self._call("press", x, y)

    def _call(self, name: str, x: int, y: int) -> None:
        QMetaObject.invokeMethod(
            self.window,
            name,
            Q_ARG("QVariant", x),
            Q_ARG("QVariant", y),
        )


class Answer(Overlay):
    """Shows what the assistant says at the bottom of the screen the user works on."""

    def __init__(self) -> None:
        super().__init__("Answer.qml")

    def show(self, text: str) -> None:
        if not self.window.property("shown"):
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            area = screen.availableGeometry()
            corner = QPoint(
                area.x() + (area.width() - self.window.width()) // 2,
                area.y() + area.height() - self.window.height(),
            )
            self.window.setPosition(corner)
        self.window.setProperty("text", text)
        self.window.setProperty("shown", True)

    def set_speaking(self, speaking: bool) -> None:  # noqa: FBT001
        self.window.setProperty("speaking", speaking)

    def hide(self) -> None:
        self.window.setProperty("shown", False)
