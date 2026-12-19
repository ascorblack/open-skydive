"""Measures what Dexter needs for a drag: the language of the instruction and the cursor's place.

Drags a card in bench/lab.py on every display. Keep your hands off the mouse while this runs.
"""

import json
import subprocess
import sys
import time
from pathlib import Path

from dexter_client import Phase, Pointer, open_session
from e2e import find_lab, read

from open_skydive.adapters import win32
from open_skydive.adapters.windows import Windows
from open_skydive.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
INSTRUCTIONS = {
    "ru": "Перетащи карточку в корзину",
    "en": 'Drag the "Карточка А" card to the "Корзина" box',
}


def drag(session, path: Path, text: str, view, where) -> dict:
    win32.user32.SetCursorPos(where.x + where.w // 2, where.y + where.h // 2)
    before = len(read(path)["dropped"]) if path.exists() else 0
    at = time.perf_counter()
    batch = session.submit([Pointer(text, view, 4.0)])
    while not batch.progress().results:
        time.sleep(0.01)
    took = time.perf_counter() - at
    time.sleep(0.2)
    result = batch.progress().results[0]
    session.stop()
    dropped = (len(read(path)["dropped"]) if path.exists() else 0) - before
    return {"dropped": dropped, "s": round(took, 2), "end": str(result.error or result.value)[:90]}


def main() -> None:
    path = ROOT / "runtime/bench/pointer.json"
    path.unlink(missing_ok=True)
    host = Windows()
    displays = host.input_desktop().display_rects()
    for display in displays:
        lab = subprocess.Popen([sys.executable, str(ROOT / "bench/lab.py"), str(path)])
        while (window := find_lab()) is None:
            time.sleep(0.1)
        time.sleep(0.5)
        win32.user32.SetWindowPos(window, 0, display.x + 300, display.y + 200, 0, 0, 0x0001)
        host.bring_forward(window)
        time.sleep(0.4)
        started = time.perf_counter()
        session = open_session(host.adapter, Settings.load().dexter_address, takeover_s=30.0)
        while session.state().phase is not Phase.READY:
            time.sleep(0.01)
        opened = time.perf_counter() - started
        chosen = session.displays()[0]
        other = next(d for d in displays if d != display)
        for shown, view in (("window", window), ("display", chosen)):
            for language, text in INSTRUCTIONS.items():
                for place, where in (("inside", display), ("other display", other)):
                    row = drag(session, path, text, view, where)
                    print(
                        json.dumps(
                            {
                                "display": f"{display.x},{display.y}",
                                "chosen": chosen == display,
                                "open_s": round(opened, 2),
                                "view": shown,
                                "language": language,
                                "cursor": place,
                                **row,
                            },
                            ensure_ascii=False,
                        ),
                        flush=True,
                    )
        session.close()
        lab.kill()
        lab.wait()
        subprocess.run(["taskkill", "/F", "/FI", "WINDOWTITLE eq Skydive Lab"], capture_output=True)
        path.unlink(missing_ok=True)
        time.sleep(0.5)


if __name__ == "__main__":
    main()
