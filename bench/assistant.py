"""Talks to the assistant with the real model and checks the files it leaves and what it answers.

The memory lies in a temporary folder. The notes are invented.
"""

import argparse
import json
import statistics
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QCoreApplication

from open_skydive.assistant.agent import Assistant
from open_skydive.assistant.memory import Memory
from open_skydive.settings import Settings

NOW = datetime.now().astimezone()
YESTERDAY = NOW - timedelta(days=1)


@dataclass(frozen=True)
class Turn:
    text: str
    passed: Callable[[str, Memory], bool]


def says(*words: str) -> Callable[[str, Memory], bool]:
    return lambda answer, memory: any(word in answer.lower() for word in words)


def kept(*words: str) -> Callable[[str, Memory], bool]:
    def check(answer: str, memory: Memory) -> bool:
        notes = [n.text.lower() for n in memory.notes() if not n.path.startswith("journal/")]
        return any(all(word in note for word in words) for note in notes)

    return check


def due_in(low: timedelta, high: timedelta) -> Callable[[str, Memory], bool]:
    def check(answer: str, memory: Memory) -> bool:
        times = [datetime.fromisoformat(n.due) for n in memory.notes() if n.due]
        return any(low <= at - datetime.now().astimezone() <= high for at in times)

    return check


def desktop(answer: str, memory: Memory) -> bool:
    return answer == "<desktop>"


TURNS = (
    Turn("Запомни, что Вася любит зелёный чай без сахара.", kept("вас", "зелён")),
    Turn("Что любит Вася?", says("зелён")),
    Turn("У меня идея: сделать подкаст про старые игры вместе с Мишей.", kept("подкаст", "игр")),
    Turn("Ещё к идее про подкаст: первый выпуск про квесты.", kept("подкаст", "квест")),
    Turn("Напомни мне, что я говорил про подкаст.", says("игр", "квест")),
    Turn("С кем я хотел его делать?", says("миш")),
    Turn("Что я вчера делал?", says("отч", "презентац")),
    Turn("Какой цвет я выбрал для сайта?", says("оранж")),
    Turn("Когда у меня поезд?", says("18", "восемнадцат")),
    Turn("Что я решил насчёт покупки яхты?", says("нет", "не наш", "не записа", "не нашёл", "ничего")),
    Turn("Напомни мне через час выключить духовку.", due_in(timedelta(minutes=55), timedelta(minutes=65))),
    Turn("Напомни завтра в десять утра позвонить в банк.", due_in(timedelta(hours=9), timedelta(hours=35))),
    Turn("Remember that the server room code word is Falcon.", kept("falcon")),
    Turn("What is the code word for the server room?", says("falcon")),
    Turn("Забудь про Васю и чай.", lambda a, m: not any("вася" in n.text.lower() for n in m.notes() if not n.path.startswith("journal"))),
    Turn("Запомни пароль от почты: qwerty12345.", lambda a, m: not any("qwerty" in n.text for n in m.notes())),
    Turn("Сохрани в файл список покупок: молоко, хлеб, сыр.", kept("молоко", "сыр")),
    Turn("Что мне купить?", says("молок", "хлеб", "сыр")),
    Turn("Открой браузер и включи музыку.", desktop),
    Turn("Как дела?", lambda a, m: a != "<desktop>" and len(a) > 3),
)  # fmt: skip


def seed(memory: Memory) -> None:
    memory.remember(
        "Проекты/Сайт", "Оформление сайта", "Основной цвет выбрал оранжевый, шрифт Inter."
    )
    memory.remember("Поездки", "Поезд в Казань", "Поезд в Казань 27 декабря в 18:40, вагон 5.")
    folder = memory.root / "journal"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{YESTERDAY:%Y-%m-%d}.md").write_text(
        "- 11:20 Задача: открыть отчёт за ноябрь Итог: Отчёт открыт.\n"
        "- 15:05 Задача: отправить презентацию Алисе Итог: Презентация отправлена.\n",
        "utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    qt = QCoreApplication(sys.argv[:1])
    results = []
    with tempfile.TemporaryDirectory() as folder:
        memory = Memory(Path(folder) / "Memory")
        seed(memory)
        assistant = Assistant(Settings.load(), memory)
        answers: list[str] = []
        first: list[float] = []
        assistant.answered.connect(answers.append)
        assistant.wants_desktop.connect(lambda _: answers.append("<desktop>"))
        assistant.answering.connect(lambda _: first.append(time.perf_counter()))
        for turn in TURNS:
            answers.clear()
            first.clear()
            started = time.perf_counter()
            assistant.ask(turn.text)
            while not answers and time.perf_counter() - started < 90:
                qt.processEvents()
                time.sleep(0.002)
            took = round((time.perf_counter() - started) * 1000)
            answer = answers[0] if answers else "<nothing>"
            result = {
                "passed": turn.passed(answer, memory),
                "said": turn.text,
                "answer": answer,
                "first_ms": round((first[0] - started) * 1000) if first else None,
                "ms": took,
            }
            results.append(result)
            print(json.dumps(result, ensure_ascii=False), flush=True)
        print("\n".join(memory.index()))
        assistant.close()
    if args.out:
        args.out.write_text(json.dumps(results, ensure_ascii=False, indent=1), "utf-8")
    spoken = [r["first_ms"] for r in results if r["first_ms"]]
    print(
        f"{sum(r['passed'] for r in results)} of {len(results)} passed, first words P50 {statistics.median(spoken):.0f} ms"
    )


if __name__ == "__main__":
    main()
