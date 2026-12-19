"""A throwaway window for end-to-end checks. It writes its state to a JSON file on every change."""

import json
import sys
import time
from pathlib import Path

from PySide6.QtCore import QMimeData, Qt, QTimer
from PySide6.QtGui import QDrag, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

TITLE = "Skydive Lab"
BUTTONS = ("Сохранить", "Отмена", "Отправить", "Refresh", "Open report", "Синяя", "Красная")
CITIES = ("Москва", "Казань", "Сочи", "Berlin", "Lisbon")


class Card(QLabel):
    def mousePressEvent(self, event):
        drag = QDrag(self)
        data = QMimeData()
        data.setText(self.text())
        drag.setMimeData(data)
        drag.exec(Qt.DropAction.MoveAction)


class Box(QFrame):
    def __init__(self, dropped):
        super().__init__()
        self.dropped = dropped
        self.setAcceptDrops(True)
        self.setFrameShape(QFrame.Shape.Box)
        self.setMinimumSize(220, 90)
        QVBoxLayout(self).addWidget(QLabel("Корзина"))

    def dragEnterEvent(self, event):
        event.acceptProposedAction()

    def dropEvent(self, event):
        self.dropped(event.mimeData().text())
        event.acceptProposedAction()


class Lab(QMainWindow):
    def __init__(self, path: Path):
        super().__init__()
        self.path = path
        self.state = {
            "clicked": [],
            "keys": [],
            "dropped": [],
            "saved": 0,
            "tab": "Главная",
        }
        self.setWindowTitle(TITLE)
        self.resize(1200, 820)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.main_page(), "Главная")
        self.tabs.addTab(self.list_page(), "Список")
        self.tabs.currentChanged.connect(lambda index: self.put("tab", self.tabs.tabText(index)))
        self.setCentralWidget(self.tabs)
        menu = self.menuBar().addMenu("Файл")
        menu.addAction("Создать", lambda: self.click("menu:Создать"))
        menu.addAction("Удалить всё", lambda: self.click("menu:Удалить всё"))
        for keys in ("Ctrl+S", "Ctrl+T", "F5"):
            QShortcut(QKeySequence(keys), self, lambda keys=keys: self.add("keys", keys))
        self.write()

    def main_page(self) -> QWidget:
        page, grid = QWidget(), QGridLayout()
        page.setLayout(grid)
        for index, name in enumerate(BUTTONS):
            button = QPushButton(name)
            button.setMinimumHeight(40)
            button.clicked.connect(lambda _=False, name=name: self.click(name))
            if name in ("Синяя", "Красная"):
                color = "#1c60d0" if name == "Синяя" else "#c02020"
                button.setStyleSheet(f"background:{color};color:white")
            grid.addWidget(button, index // 4, index % 4)
        self.name = self.line("Имя", grid, 2)
        self.search = self.line("Поиск", grid, 3)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Заметка")
        self.text.setAccessibleName("Заметка")
        self.text.textChanged.connect(lambda: self.put("text", self.text.toPlainText()))
        grid.addWidget(self.text, 4, 0, 1, 4)
        row = QHBoxLayout()
        for label in ("Тёмная тема", "Уведомления"):
            check = QCheckBox(label)
            check.toggled.connect(lambda on, label=label: self.put(label, on))
            row.addWidget(check)
        city = QComboBox()
        city.setAccessibleName("Город")
        city.addItems(CITIES)
        city.currentTextChanged.connect(lambda text: self.put("city", text))
        row.addWidget(QLabel("Город"))
        row.addWidget(city)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setAccessibleName("Громкость")
        slider.valueChanged.connect(lambda value: self.put("slider", value))
        row.addWidget(QLabel("Громкость"))
        row.addWidget(slider)
        grid.addLayout(row, 5, 0, 1, 4)
        card = Card("Карточка А")
        card.setStyleSheet("background:#ffe08a;padding:18px;border:1px solid #a80")
        grid.addWidget(card, 6, 0)
        grid.addWidget(Box(lambda text: self.add("dropped", text)), 6, 2, 1, 2)
        return page

    def line(self, label: str, grid: QGridLayout, row: int) -> QLineEdit:
        edit = QLineEdit()
        edit.setAccessibleName(label)
        edit.textChanged.connect(lambda text: self.put(label, text))
        edit.returnPressed.connect(lambda: self.add("keys", f"{label}:Enter"))
        grid.addWidget(QLabel(label), row, 0)
        grid.addWidget(edit, row, 1, 1, 3)
        return edit

    def list_page(self) -> QWidget:
        rows = QListWidget()
        rows.addItems([f"Запись {number}" for number in range(1, 201)])
        rows.currentTextChanged.connect(lambda text: self.put("row", text))
        rows.verticalScrollBar().valueChanged.connect(lambda at: self.put("scroll", at))
        return rows

    def click(self, name: str) -> None:
        self.add("clicked", name)

    def add(self, key: str, value: str) -> None:
        self.state[key].append(value)
        self.write()

    def put(self, key: str, value) -> None:
        self.state[key] = value
        self.write()

    def write(self) -> None:
        fresh = self.path.with_suffix(".tmp")
        fresh.write_text(json.dumps(self.state, ensure_ascii=False), "utf-8")
        while True:
            try:
                fresh.replace(self.path)
            except PermissionError:
                # The test is reading the file at this moment.
                time.sleep(0.002)
            else:
                return


def main() -> None:
    app = QApplication(sys.argv[:1])
    lab = Lab(Path(sys.argv[1]))
    if len(sys.argv) > 2:
        image = Path(sys.argv[2])
        lab.show()
        QTimer.singleShot(300, lambda: (lab.grab().save(str(image), quality=85), app.quit()))
    else:
        lab.showNormal()
        lab.raise_()
        lab.activateWindow()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
