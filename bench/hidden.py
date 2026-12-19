"""Presses controls of bench/lab.py on a desktop of its own, which no monitor shows.

Nothing here touches the user's screen, mouse or keyboard. Real input cannot reach such a desktop,
so this checks UI Automation only.
"""

import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

from e2e import read

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = "skydive-check"
GENERIC_ALL = 0x10000000
EXPECTED = {
    "Сохранить": lambda s: s["clicked"] == ["Сохранить"],
    "Отмена": lambda s: s["clicked"][-1:] == ["Отмена"],
    "Тёмная тема": lambda s: s.get("Тёмная тема") is True,
    "Список": lambda s: s["tab"] == "Список",
}


class StartupInfo(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("numbers", wintypes.DWORD * 8),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.c_void_p),
        ("handles", wintypes.HANDLE * 3),
    ]


def start(command: list[str]) -> tuple[int, int]:
    info = StartupInfo(cb=ctypes.sizeof(StartupInfo), lpDesktop=DESKTOP)
    made = (wintypes.HANDLE * 4)()
    line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
    if not ctypes.windll.kernel32.CreateProcessW(
        None, line, None, None, False, 0, None, str(ROOT), ctypes.byref(info), ctypes.byref(made)
    ):
        raise ctypes.WinError()
    return made[0], ctypes.cast(made, ctypes.POINTER(wintypes.DWORD))[4]


def inside(state: Path, out: Path) -> None:
    from open_skydive.adapters import win32
    from open_skydive.adapters.win_elements import WindowElements

    find = ctypes.windll.user32.FindWindowW
    find.restype = ctypes.c_void_p
    deadline = time.monotonic() + 15
    while not (window := find(None, "Skydive Lab")) and time.monotonic() < deadline:
        time.sleep(0.1)
    time.sleep(0.5)
    lines = [f"window {bool(window)}, shown desktop {win32.user32.GetForegroundWindow()}"]
    elements = WindowElements()
    elements.front = lambda: window
    seen = {e.label: e for e in elements.read(5)}
    lines.append(f"{len(seen)} controls")
    for label, passed in EXPECTED.items():
        at = time.perf_counter()
        pressed = elements.press(seen[label], 2)
        took = round((time.perf_counter() - at) * 1000)
        time.sleep(0.3)
        lines.append(f"{label}: pressed {pressed} in {took} ms, worked {passed(read(state))}")
    out.write_text("\n".join(lines), "utf-8")


def main() -> None:
    state, out = ROOT / "runtime/bench/hidden.json", ROOT / "runtime/bench/hidden.txt"
    if len(sys.argv) > 1:
        try:
            inside(state, out)
        except Exception as error:  # noqa: BLE001
            out.write_text(f"failed: {error!r}", "utf-8")
        return
    for path in (state, out):
        path.unlink(missing_ok=True)
    create = ctypes.windll.user32.CreateDesktopW
    create.restype = ctypes.c_void_p
    if not create(DESKTOP, None, None, 0, GENERIC_ALL, None):
        raise ctypes.WinError()
    _, lab = start([sys.executable, "bench/lab.py", str(state)])
    start([sys.executable, "-X", "utf8", "bench/hidden.py", "inside"])
    deadline = time.monotonic() + 40
    while not out.exists() and time.monotonic() < deadline:
        time.sleep(0.2)
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(lab)], capture_output=True, check=False)
    print(out.read_text("utf-8") if out.exists() else "no answer from the hidden desktop")


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
