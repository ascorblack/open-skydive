"""Short spoken commands that need no model.

A whole utterance either matches one entry exactly or goes to the planner. Spoken text only ever
selects an entry from these tables. It never reaches a shell.
"""

import threading
import time
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, Protocol

from dexter_client import ScreenPoint

from open_skydive.elements import Element, find_element, plain, risky

SCROLL_NOTCHES = 5
SMALL_SCROLL_NOTCHES = 2
PAGE_NOTCHES = 12
VOLUME_STEPS = 5
BETWEEN_CHORDS_S = 0.01


@dataclass(frozen=True)
class Keys:
    """Chords pressed one after another."""

    chords: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class ScrollBy:
    notches: int


@dataclass(frozen=True)
class OpenApp:
    """`name` is a key of SYSTEM_APPS or a spoken name to look up in the Start menu."""

    name: str


@dataclass(frozen=True)
class SwitchTo:
    name: str


@dataclass(frozen=True)
class ClickLabel:
    label: str


@dataclass(frozen=True)
class Again:
    """Repeats the last command."""


@dataclass(frozen=True)
class Stop:
    pass


type Command = Keys | ScrollBy | OpenApp | SwitchTo | ClickLabel | Again | Stop


def chord(*keys: str, times: int = 1) -> Keys:
    return Keys((keys,) * times)


COMMANDS: dict[Command, tuple[str, ...]] = {
    Stop(): (
        "стоп", "остановись", "остановить", "хватит", "прекрати", "замри",
        "stop", "stop it", "halt", "cancel",
    ),
    Again(): (
        "еще", "еще немного", "еще раз", "еще чуть чуть", "повтори", "дальше",
        "more", "a bit more", "a little more", "again", "once more", "one more time",
    ),
    ScrollBy(-SCROLL_NOTCHES): (
        "прокрути вниз", "прокрутить вниз", "прокрутим вниз", "листай вниз", "вниз",
        "промотай вниз", "ниже", "scroll down", "go down",
    ),
    ScrollBy(SCROLL_NOTCHES): (
        "прокрути вверх", "прокрутить вверх", "прокрутим вверх", "листай вверх", "вверх",
        "промотай вверх", "выше", "scroll up", "go up",
    ),
    ScrollBy(-SMALL_SCROLL_NOTCHES): (
        "прокрути немного вниз", "прокрути чуть вниз", "чуть ниже", "немного ниже",
        "scroll down a little", "scroll down a bit",
    ),
    ScrollBy(SMALL_SCROLL_NOTCHES): (
        "прокрути немного вверх", "прокрути чуть вверх", "чуть выше", "немного выше",
        "scroll up a little", "scroll up a bit",
    ),
    ScrollBy(-PAGE_NOTCHES): ("страница вниз", "на страницу вниз", "page down"),
    ScrollBy(PAGE_NOTCHES): ("страница вверх", "на страницу вверх", "page up"),
    chord("ctrl", "home"): ("в начало", "в самое начало", "в самый верх", "scroll to the top"),
    chord("ctrl", "end"): ("в конец", "в самый конец", "в самый низ", "scroll to the bottom"),
    chord("ctrl", "t"): (
        "новая вкладка", "открой новую вкладку", "открыть новую вкладку", "создай вкладку",
        "new tab", "open a new tab", "open new tab",
    ),
    chord("ctrl", "shift", "t"): (
        "верни вкладку", "верни закрытую вкладку", "восстанови вкладку", "reopen the tab",
        "reopen closed tab",
    ),
    chord("ctrl", "tab"): ("следующая вкладка", "переключи вкладку", "next tab"),
    chord("ctrl", "shift", "tab"): ("предыдущая вкладка", "прошлая вкладка", "previous tab"),
    chord("alt", "left"): ("назад", "вернись назад", "вернуться назад", "go back", "back"),
    chord("alt", "right"): ("вперед", "go forward", "forward"),
    chord("f5"): (
        "обнови", "обнови страницу", "обновить страницу", "refresh", "refresh the page",
        "reload the page",
    ),
    chord("alt", "tab"): (
        "переключись на предыдущее окно", "предыдущее окно", "прошлое окно", "переключи окно",
        "switch to the previous window", "previous window", "switch window", "switch windows",
    ),
    chord("cmd", "down", times=2): (
        "сверни окно", "свернуть окно", "сверни", "minimize", "minimize the window",
        "minimize window",
    ),
    chord("cmd", "up"): (
        "разверни окно", "развернуть окно", "разверни", "на весь экран", "maximize",
        "maximize the window", "maximize window",
    ),
    chord("cmd", "left"): ("окно влево", "окно слева", "snap left", "window to the left"),
    chord("cmd", "right"): ("окно вправо", "окно справа", "snap right", "window to the right"),
    chord("cmd", "d"): (
        "покажи рабочий стол", "сверни все", "сверни все окна", "show the desktop",
        "show desktop", "minimize everything",
    ),
    chord("ctrl", "a"): ("выдели все", "выделить все", "выбери все", "select all", "select everything"),
    chord("ctrl", "c"): ("скопируй", "копировать", "скопировать", "скопируй это", "copy", "copy that", "copy this"),
    chord("ctrl", "v"): ("вставь", "вставить", "вставь это", "paste", "paste it", "paste that"),
    chord("ctrl", "x"): ("вырежи", "вырезать", "cut", "cut that"),
    chord("ctrl", "z"): (
        "отмени", "отменить", "отмени последнее действие", "отмени действие", "верни как было",
        "undo", "undo that", "undo the last action",
    ),
    chord("ctrl", "y"): ("повтори действие", "верни отмененное", "redo", "redo that"),
    chord("ctrl", "s"): ("сохрани файл", "сохранить файл", "save the file", "save file"),
    chord("ctrl", "f"): ("найди на странице", "поиск на странице", "find on page", "find on the page"),
    chord("enter"): (
        "нажми enter", "нажми энтер", "нажми интер", "нажми ввод", "энтер", "ввод", "enter",
        "press enter", "hit enter",
    ),
    chord("esc"): ("нажми escape", "нажми эскейп", "эскейп", "escape", "press escape"),
    chord("tab"): ("нажми tab", "нажми таб", "press tab"),
    chord("space"): ("нажми пробел", "пробел", "press space"),
    chord("backspace"): ("сотри символ", "backspace", "press backspace"),
    chord("ctrl", "="): (
        "увеличь масштаб", "крупнее", "приблизь", "zoom in", "increase zoom",
    ),
    chord("ctrl", "-"): ("уменьши масштаб", "мельче", "отдали", "zoom out", "decrease zoom"),
    chord("ctrl", "0"): ("обычный масштаб", "сбрось масштаб", "reset zoom", "actual size"),
    chord("media_volume_down", times=VOLUME_STEPS): (
        "тише", "потише", "сделай тише", "сделай потише", "убавь громкость", "уменьши громкость",
        "quieter", "volume down", "turn it down",
    ),
    chord("media_volume_up", times=VOLUME_STEPS): (
        "громче", "погромче", "сделай громче", "сделай погромче", "прибавь громкость",
        "увеличь громкость", "louder", "volume up", "turn it up",
    ),
    chord("media_volume_mute"): ("выключи звук", "без звука", "включи звук", "mute", "unmute"),
    chord("media_play_pause"): (
        "пауза", "поставь на паузу", "воспроизведи", "pause", "play",
    ),
}  # fmt: skip

BROWSER = "browser"
SYSTEM_APPS = {
    "calc.exe": ("калькулятор", "calculator"),
    "notepad.exe": ("блокнот", "notepad", "нотпад"),
    BROWSER: ("браузер", "browser", "web browser"),
    "explorer.exe": ("проводник", "файлы", "file explorer", "explorer"),
    "ms-settings:": ("настройки", "параметры", "settings", "параметры windows"),
    "mspaint.exe": ("paint", "паинт", "пейнт"),
    "taskmgr.exe": ("диспетчер задач", "task manager"),
    "ms-screenclip:": ("ножницы", "snipping tool"),
}
OPEN_VERBS = ("открой", "открыть", "запусти", "запустить", "open the", "open", "launch", "start")
SWITCH_VERBS = ("переключись на", "перейди в", "switch to", "go to")
CLICK_VERBS = (
    "нажми на кнопку", "нажми кнопку", "нажми на", "нажми", "кликни на", "кликни по", "кликни",
    "выбери", "открой вкладку", "перейди на вкладку", "click on the", "click on", "click the", "click", "press the",
)  # fmt: skip
CLICK_SUFFIXES = (" button", " tab", " link")
COURTESY = ("пожалуйста ", "please ", "а теперь ", "теперь ", "now ", "ну ", "так ")
MAX_LABEL_WORDS = 4


def phrase_table() -> dict[str, Command]:
    table: dict[str, Command] = {
        plain(phrase): command for command, phrases in COMMANDS.items() for phrase in phrases
    }
    for target, names in SYSTEM_APPS.items():
        for name in names:
            table.update({plain(f"{verb} {name}"): OpenApp(target) for verb in OPEN_VERBS})
    return table


PHRASES = phrase_table()


def match(text: str) -> Command | None:
    """Reads one whole utterance. A clause after the first one sends it all to the planner."""
    spoken = plain(text)
    for word in COURTESY:
        spoken = spoken.removeprefix(word).removesuffix(f" {word.strip()}")
    if spoken in PHRASES:
        return PHRASES[spoken]
    if any(mark in text.strip().rstrip(".!?") for mark in ",.;!?"):
        return None
    for verb in CLICK_VERBS:
        if spoken.startswith(f"{verb} "):
            label = spoken.removeprefix(f"{verb} ")
            for suffix in CLICK_SUFFIXES:
                label = label.removesuffix(suffix)
            return ClickLabel(label) if len(label.split()) <= MAX_LABEL_WORDS else None
    for verbs, make in ((OPEN_VERBS, OpenApp), (SWITCH_VERBS, SwitchTo)):
        for verb in verbs:
            name = spoken.removeprefix(f"{verb} ")
            if name != spoken and len(name.split()) <= MAX_LABEL_WORDS:
                return make(name)
    return None


def certain(command: Command | None) -> bool:
    """A command that is complete as it stands, so nothing is gained by waiting for more words."""
    if isinstance(command, OpenApp):
        return command.name in SYSTEM_APPS
    return command is not None and not isinstance(command, ClickLabel | SwitchTo)


class Host(Protocol):
    """What the fast path needs from the operating system."""

    def input_desktop(self) -> Any: ...

    def read_elements(self) -> tuple[Element, ...]: ...

    def press(self, element: Element) -> bool: ...

    def require_input_allowed(self) -> None: ...

    def borrowed_cursor(self) -> AbstractContextManager[None]: ...

    def open_app(self, name: str) -> bool: ...

    def switch_to(self, name: str) -> bool: ...

    def scroll(self, notches: int) -> None: ...


class FastPath:
    def __init__(self, host: Host) -> None:
        self.host = host
        self.stopped = threading.Event()
        self.last: Command | None = None
        self.lock = threading.Lock()

    def stop(self) -> None:
        self.stopped.set()

    def run(self, command: Command) -> bool:
        """Carries the command out. False means the planner has to do it."""
        with self.lock:
            self.stopped.clear()
            if isinstance(command, Again):
                if self.last is None:
                    return False
                command = self.last
            if isinstance(command, OpenApp):
                return self.host.open_app(command.name)
            if isinstance(command, SwitchTo):
                return self.host.switch_to(command.name)
            self.host.require_input_allowed()
            if isinstance(command, ClickLabel):
                return self.click(command.label)
            if isinstance(command, Keys | ScrollBy):
                self.act(command)
                self.last = command
            return True

    def click(self, label: str) -> bool:
        element = find_element(self.host.read_elements(), label)
        if element is None or risky(element.label):
            return False
        if self.host.press(element):
            return True
        point = ScreenPoint(element.x, element.y)
        with self.host.borrowed_cursor():
            self.host.input_desktop().click(point, "left", 1, self.stopped)
        return True

    def act(self, command: Keys | ScrollBy) -> None:
        if isinstance(command, ScrollBy):
            with self.host.borrowed_cursor():
                self.host.scroll(command.notches)
            return
        desktop = self.host.input_desktop()
        try:
            for keys in command.chords:
                desktop.press_keys(list(keys), self.stopped)
                time.sleep(BETWEEN_CHORDS_S)
        finally:
            desktop.release_all()
