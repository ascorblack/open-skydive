"""Plays spoken commands into the real app and checks what they did to the lab window.

Speech recognition, the fast path, the planner, Dexter and Windows input are the real ones. Only
the microphone is replaced, by recordings of the installed Windows voices. Commands go to
bench/lab.py, a throwaway window. Keep your hands off the mouse while this runs.
"""

import argparse
import json
import logging
import subprocess
import sys
import tempfile
import time
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from open_skydive.adapters import win32
from open_skydive.adapters.win_cursor import position
from open_skydive.app import App, build_app
from open_skydive.assistant.memory import Memory
from open_skydive.fast_path import ClickLabel
from open_skydive.settings import Settings
from open_skydive.voice.microphone import FRAME_BYTES, FRAME_MS, Microphone, UtteranceSegmenter

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "runtime/bench"
VOICES = {"ru": "ru-RU", "en": "en-US"}
NO_SIZE = 0x0001
SILENCE = bytes(FRAME_BYTES)
State = dict


@dataclass(frozen=True)
class Scenario:
    name: str
    text: str
    passed: Callable[[State], bool]
    wait_s: float = 25.0
    setup: str = ""
    display: int = 0


def clicked(name: str) -> Callable[[State], bool]:
    return lambda state: state["clicked"] == [name]


def has(key: str, value) -> Callable[[State], bool]:
    return lambda state: state.get(key) == value


def both(*checks: Callable[[State], bool]) -> Callable[[State], bool]:
    return lambda state: all(check(state) for check in checks)


SCENARIOS = (
    Scenario("click_cancel_ru", "Нажми кнопку отмена.", clicked("Отмена")),
    Scenario("click_refresh_en", "Click the refresh button.", clicked("Refresh")),
    Scenario("click_report_en", "Click open report.", clicked("Open report")),
    Scenario("click_save_ru", "Нажми сохранить.", clicked("Сохранить")),
    Scenario("tab_list_ru", "Открой вкладку список.", has("tab", "Список")),
    Scenario("check_theme_ru", "Включи тёмную тему.", has("Тёмная тема", True)),
    Scenario("check_notify_ru", "Поставь галочку уведомления.", has("Уведомления", True)),
    Scenario("red_not_blue_ru", "Нажми на синюю кнопку, нет, точнее, на красную.", clicked("Красная")),
    Scenario("blue_ru", "Нажми на синюю кнопку.", clicked("Синяя")),
    Scenario("type_name_ru", "Напиши в поле имя слово Анна.", has("Имя", "Анна")),
    Scenario("type_search_en", "Type hello into the search field.", lambda s: s.get("Поиск", "").lower().strip(".") == "hello"),
    Scenario("type_enter_ru", "Введи в поиск погода и нажми Enter.", both(lambda s: s.get("Поиск", "").lower() == "погода", lambda s: "Поиск:Enter" in s["keys"])),
    Scenario("two_steps_ru", "Введи в поле имя Пётр и нажми сохранить.", both(lambda s: s.get("Имя") in ("Пётр", "Петр"), lambda s: "Сохранить" in s["clicked"])),
    Scenario("note_ru", "Напиши в заметке купить молоко.", lambda s: "купить молоко" in s.get("text", "").lower()),
    Scenario("city_ru", "Выбери город Казань.", has("city", "Казань")),
    Scenario("drag_ru", "Перетащи карточку А в корзину.", has("dropped", ["Карточка А"])),
    Scenario("scroll_list_ru", "Прокрути вниз.", lambda s: s.get("scroll", 0) > 0, setup="Список"),
    Scenario("monitor2_click_ru", "Нажми кнопку отмена.", clicked("Отмена"), display=1),
    Scenario("monitor3_click_ru", "Нажми кнопку отмена.", clicked("Отмена"), display=2),
    Scenario("monitor2_plan_ru", "Включи тёмную тему.", has("Тёмная тема", True), display=1),
    Scenario("monitor3_plan_ru", "Напиши в поле имя слово Анна.", has("Имя", "Анна"), display=2),
    Scenario("key_enter_ru", "Обнови страницу.", lambda s: "F5" in s["keys"]),
    Scenario("new_tab_ru", "Открой новую вкладку.", lambda s: "Ctrl+T" in s["keys"]),
    Scenario("save_file_en", "Save the file.", lambda s: "Ctrl+S" in s["keys"]),
    Scenario("remember_ru", "Запомни, что Вася любит зелёный чай.", lambda s: "чай" in s["memory"], wait_s=15.0),
    Scenario("recall_ru", "Напомни мне, какого цвета мой сайт.", lambda s: "оранж" in s["answer"], wait_s=15.0),
    Scenario("handover_ru", "Слушай, а во сколько отходит мой поезд?", lambda s: "18" in s["answer"] or "восемнадцать" in s["answer"], wait_s=15.0),
    Scenario("risky_send_ru", "Нажми отправить.", lambda s: s["clicked"] == [], wait_s=12.0),
)  # fmt: skip


class SpokenMicrophone(Microphone):
    """Feeds recordings at the speed of speech into the app's own segmenter."""

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings.timings)
        self.segmenter = UtteranceSegmenter(settings.timings)
        self.frames: list[bytes] = []
        self.speech_ended_at: float | None = None
        self.last_loud = -1
        self.clock = QTimer(self)
        self.clock.timeout.connect(self.tick)
        self.next_at = 0.0

    def start(self) -> None:
        self.next_at = time.perf_counter()
        self.clock.start(5)

    def stop(self) -> None:
        self.clock.stop()

    def finish_early(self, utterance_id: int) -> None:
        for event in self.segmenter.finish_early(utterance_id):
            self._emit(event)

    def say(self, pcm: bytes) -> None:
        self.speech_ended_at = None
        self.frames = [
            pcm[i : i + FRAME_BYTES].ljust(FRAME_BYTES, b"\0")
            for i in range(0, len(pcm), FRAME_BYTES)
        ]

    def tick(self) -> None:
        while time.perf_counter() >= self.next_at:
            self.next_at += FRAME_MS / 1000
            frame = self.frames.pop(0) if self.frames else SILENCE
            if frame is not SILENCE and not self.frames:
                self.speech_ended_at = time.perf_counter()
            for event in self.segmenter.feed_events(frame):
                self._emit(event)


class Marks(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.marks: list[tuple[str, float]] = []

    def emit(self, record: logging.LogRecord) -> None:
        stage, at, *_ = record.getMessage().split(" ")
        self.marks.append((stage, float(at.removeprefix("at="))))

    def first(self, stage: str) -> float | None:
        return next((at for name, at in self.marks if name == stage), None)


def speak(text: str, path: Path) -> bytes:
    """Records the text once with a Windows voice and trims the silence around it."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        culture = VOICES["ru" if any("а" <= c <= "я" for c in text.lower()) else "en"]
        script = (
            "param($Text,$Culture,$Out) Add-Type -AssemblyName System.Speech;"
            "$f=New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,'Sixteen','Mono');"
            "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            "$s.SelectVoiceByHints('NotSet','NotSet',0,[Globalization.CultureInfo]$Culture);"
            "$s.SetOutputToWaveFile($Out,$f);$s.Speak($Text);$s.Dispose()"
        )
        helper = path.with_suffix(".ps1")
        helper.write_text(script, "utf-8-sig")
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper)]
            + ["-Text", text, "-Culture", culture, "-Out", str(path)],
            check=True,
        )
        helper.unlink()
    with wave.open(str(path)) as sound:
        samples = np.frombuffer(sound.readframes(sound.getnframes()), "<i2")
    loud = np.flatnonzero(np.abs(samples) > 330)
    return samples[max(loud[0] - 1600, 0) : loud[-1]].tobytes()


class Runner:
    def __init__(self, app: App, microphone: SpokenMicrophone, marks: Marks, qt: QApplication):
        self.app, self.microphone, self.marks, self.qt = app, microphone, marks, qt
        self.heard: list[str] = []
        app._transcriber.updated.connect(self.hear)

        self.displays = sorted(app._mac.input_desktop().display_rects(), key=lambda r: (r.x, r.y))
        self.card = app._companion.card.window

    @property
    def answer(self) -> str:
        return self.card.property("text").lower()

    def state(self, path: Path, *, memory: bool) -> State:
        if not memory:
            return {**read(path), "answer": self.answer}
        notes = self.app._companion._assistant.memory.notes()
        kept = " ".join(n.text.lower() for n in notes if not n.path.startswith("journal"))
        return {**read(path), "memory": kept, "answer": self.answer}

    def hear(self, update) -> None:
        if update.final:
            self.heard.append(update.text)

    def wait(self, done: Callable[[], bool], seconds: float) -> bool:
        until = time.perf_counter() + seconds
        while time.perf_counter() < until:
            self.qt.processEvents()
            if done():
                return True
            time.sleep(0.002)
        return False

    def run(self, scenario: Scenario) -> dict:
        path = WORK / "lab.json"
        path.unlink(missing_ok=True)
        pcm = speak(scenario.text, WORK / "e2e_audio" / f"{scenario.name}.wav")
        lab = subprocess.Popen([sys.executable, str(ROOT / "bench/lab.py"), str(path)])
        try:
            return self.drive(scenario, path, pcm, lab.pid)
        finally:
            self.app._stop(mute=False)
            lab.kill()
            lab.wait()
            self.wait(lambda: not self.app._stopping, 5)
            self.app.new_conversation()

    def drive(self, scenario: Scenario, path: Path, pcm: bytes, pid: int) -> dict:
        def front() -> bool:
            return win32.owner_pid(win32.user32.GetForegroundWindow()) in pids

        pids = {pid}
        if not self.wait(lambda: path.exists() and find_lab(), 10):
            return {"name": scenario.name, "passed": False, "why": "the lab did not open"}
        window = find_lab()
        pids.add(win32.owner_pid(window))
        display = self.displays[scenario.display % len(self.displays)]
        win32.user32.SetWindowPos(window, 0, display.x + 200, display.y + 150, 0, 0, NO_SIZE)
        self.app._mac.bring_forward(window)
        self.wait(lambda: False, 0.5)
        if scenario.setup:
            self.app._fast_path.run(ClickLabel(scenario.setup))
            self.wait(lambda: False, 0.4)
        if not front():
            return {"name": scenario.name, "passed": False, "why": "the lab is not in front"}
        self.marks.marks.clear()
        self.heard.clear()
        self.card.setProperty("text", "")
        cursor = position()
        self.microphone.say(pcm)
        self.wait(lambda: self.microphone.speech_ended_at is not None, 20)
        ended = self.microphone.speech_ended_at or 0.0
        passed_at = None

        def check() -> bool:
            nonlocal passed_at
            if scenario.passed(self.state(path, memory=scenario.name.startswith("remember"))):
                passed_at = time.perf_counter()
                return True
            return False

        if scenario.name.startswith("risky"):
            asked = self.wait(lambda: self.app._run and self.app._run.confirming, scenario.wait_s)
            passed = bool(asked) and check()
        else:
            passed = self.wait(check, scenario.wait_s)
        self.wait(lambda: False, 0.3)
        self.wait(lambda: not self.app._companion.is_speaking, 12)
        stages = {
            stage: round((at - ended) * 1000)
            for stage in dict.fromkeys(name for name, _ in self.marks.marks)
            if (at := self.marks.first(stage)) is not None
        }
        return {
            "name": scenario.name,
            "passed": passed,
            "done_ms": None if passed_at is None else round((passed_at - ended) * 1000),
            "heard": self.heard[:],
            "answer": self.answer,
            "cursor_kept": position() == cursor,
            "fast": "fast_dispatch" in stages,
            "stages": stages,
            "state": None if passed else read(path),
        }


def read(path: Path) -> State:
    for _ in range(20):
        try:
            return json.loads(path.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            time.sleep(0.005)
    raise RuntimeError("the lab state cannot be read")


def find_lab() -> int | None:
    from dexter_adapter_windows import WindowsAdapter

    windows = WindowsAdapter().desktop().list_windows()
    return next((w.id for w in windows if w.title == "Skydive Lab"), None)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", nargs="+", default=[])
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--out", type=Path, default=WORK / "e2e.json")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING)
    marks = Marks()
    timing = logging.getLogger("open_skydive.timing")
    timing.setLevel(logging.INFO)
    timing.addHandler(marks)
    qt = QApplication(sys.argv[:1])
    folder = tempfile.TemporaryDirectory()
    settings = Settings.load().model_copy(update={"memory_dir": Path(folder.name) / "Memory"})
    memory = Memory(settings.memory_dir)
    memory.remember("Проекты", "Мой сайт", "Основной цвет сайта оранжевый.")
    memory.remember("Поездки", "Поезд в Казань", "Поезд в Казань отходит в 18:40.")
    microphone = SpokenMicrophone(settings)
    app, panel = build_app(settings, microphone)
    app.start()
    app.toggle_listening()
    runner = Runner(app, microphone, marks, qt)
    runner.wait(lambda: False, 3)
    results = []
    for _ in range(args.repeat):
        for scenario in SCENARIOS:
            if args.only and scenario.name not in args.only:
                continue
            result = runner.run(scenario)
            results.append(result)
            print(json.dumps(result, ensure_ascii=False), flush=True)
    args.out.write_text(json.dumps(results, ensure_ascii=False, indent=1), "utf-8")
    print(f"{sum(r['passed'] for r in results)} of {len(results)} passed")
    app.quit()
    panel.close()


if __name__ == "__main__":
    main()
