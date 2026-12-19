"""Finds installed applications by the names in the Start menu."""

import os
import winreg
from difflib import SequenceMatcher
from pathlib import Path

from open_skydive.elements import CLOSE_ENOUGH, plain

START_MENUS = (
    Path(os.environ["PROGRAMDATA"], r"Microsoft\Windows\Start Menu\Programs"),
    Path(os.environ["APPDATA"], r"Microsoft\Windows\Start Menu\Programs"),
)
BROWSER_CHOICE = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"
NOT_APPS = ("uninstall", "удалить", "удаление", "readme", "help", "website", "documentation")
SPOKEN_NAMES = {
    "хром": "google chrome",
    "гугл хром": "google chrome",
    "телеграм": "telegram",
    "телеграмм": "telegram",
    "дискорд": "discord",
    "фаерфокс": "firefox",
    "файрфокс": "firefox",
    "эдж": "microsoft edge",
    "ворд": "word",
    "эксель": "excel",
    "вс код": "visual studio code",
    "вижуал студио код": "visual studio code",
    "обс": "obs studio",
    "стим": "steam",
    "гитхаб десктоп": "github desktop",
}


def spoken_name(name: str) -> str:
    words = plain(name)
    return SPOKEN_NAMES.get(words, words)


def best_name(wanted: str, names: dict[str, str]) -> str | None:
    """`names` maps a plain name to its target. Exact wins over a prefix and a close spelling."""
    wanted = spoken_name(wanted)
    if wanted in names:
        return names[wanted]
    starts = sorted((name for name in names if name.startswith(f"{wanted} ")), key=len)
    if starts:
        return names[starts[0]]
    score, name = max(
        ((SequenceMatcher(None, name, wanted).ratio(), name) for name in names), default=(0.0, "")
    )
    return names[name] if score >= CLOSE_ENOUGH else None


def start_menu() -> dict[str, str]:
    found: dict[str, str] = {}
    for folder in START_MENUS:
        for path in folder.rglob("*.lnk"):
            name = plain(path.stem)
            if not any(word in name for word in NOT_APPS):
                found.setdefault(name, str(path))
    return found


def find_app(name: str) -> str | None:
    return best_name(name, start_menu())


def default_browser() -> str | None:
    """The executable behind https links, so opening the browser loads no page."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, BROWSER_CHOICE) as key:
            program = winreg.QueryValueEx(key, "ProgId")[0]
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{program}\shell\open\command") as key:
            command = winreg.QueryValueEx(key, "")[0]
    except OSError:
        return None
    path = command.split('"')[1] if command.startswith('"') else command.split(" ")[0]
    return path if Path(path).is_file() else None
