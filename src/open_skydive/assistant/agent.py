"""The personal assistant: keeps notes, finds them again and answers aloud.

It runs beside a desktop task and shares nothing with it but the model server. Each request starts
with the notes that match its words, so most answers take one model call. What the tools returned is
dropped when the request ends. Older exchanges are in the journal, where search finds them.
"""

import json
import logging
import re
import threading
from collections import deque
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from importlib import resources
from typing import Any

import httpx
from PySide6.QtCore import QObject, Signal

from open_skydive.agent.compact import TEXT, record
from open_skydive.assistant.memory import INBOX, JOURNAL, REMINDERS, Memory, MemoryRefused
from open_skydive.settings import Settings
from open_skydive.timing import mark

logger = logging.getLogger(__name__)

DAY = timedelta(days=1)
MAX_STEPS = 6
KEPT_EXCHANGES = 12
JOURNAL_LINES = 12
NOTE_LIMIT = 6000
ANSWER_TOKENS = 1500
TIMEOUT = httpx.Timeout(60, connect=5)
FAILED = "Не получилось ответить: сервер модели недоступен."
KEPT_ANYWAY = "Модель недоступна, но я записал это дословно."
TOO_LONG = "Не смог разобраться за несколько шагов. Попробуй сказать иначе."

# Sure signs that the words are for the assistant. The planner hands over everything it recognises
# beyond these.
KEEP = re.compile(
    r"^(?:пожалуйста )?(?:запомни|запиши (?:идею|мысль|себе|в память|в заметки|на память)"
    r"|(?:у меня|есть|появилась) (?:есть |появилась |тут )?(?:одна |такая )?(?:идея|мысль)"
    r"|remember|note to self|make a note|i have an idea)\b",
    re.IGNORECASE,
)
ASK = re.compile(
    r"^(?:пожалуйста )?(?:напомни|забудь|что (?:я|мы|ты) .*(?:говорил|делал|записал|записыва|помни|знаешь)"
    r"|что у меня (?:записано|в заметках|в памяти)|(?:найди|поищи|посмотри) (?:в|мои|у себя в) "
    r"(?:мо[её]й |моих |своей )?(?:памят|заметк)|ты помнишь|remind me|forget (?:about|that)"
    r"|do you remember|what did i|what do you (?:know|remember))",
    re.IGNORECASE,
)


CLAIMS = re.compile(
    r"\b(?:запомнил|записал|записано|сохранил|поставил|поставлено|saved|noted|remembered|забыл|удалил|убрал|убрано|forgot|deleted|removed)",
    re.I,
)
CHANGE = re.compile(r"^(?:пожалуйста )?(?:забудь|удали|forget)\b", re.IGNORECASE)
YEAR = re.compile(r"\b20\d\d\b|\bгод|\byear|\bлет\b", re.IGNORECASE)
NOT_DONE = "Ты ещё ничего не сделал. Сначала шаг remember, remind, file или forget, потом say."


def step(kind: str, **fields: Any) -> dict[str, Any]:
    return record(kind={"const": kind}, **fields)


FORMAT = {
    "format": {
        "type": "json_schema",
        "name": "step",
        "strict": True,
        "schema": {
            "anyOf": [
                step("say", text=TEXT),
                step("remember", folder=TEXT, title=TEXT, text=TEXT),
                step(
                    "remind",
                    at={
                        "type": "string",
                        "pattern": r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}$",
                    },
                    text=TEXT,
                ),
                step("file", path=TEXT, text=TEXT),
                step("search", query=TEXT),
                step("read", path=TEXT),
                step("forget", path=TEXT),
                step("desktop"),
            ]
        },
    }
}
SPOKEN = re.compile(r'"kind"\s*:\s*"say"\s*,\s*"text"\s*:\s*"((?:[^"\\]|\\.)*)')


def spoken_before(reply: str) -> dict[str, Any]:
    """An earlier reply in the one form both llama.cpp and vLLM read."""
    content = [{"type": "output_text", "text": reply}]
    return {"type": "message", "role": "assistant", "content": content}


def for_assistant(text: str) -> bool:
    words = " ".join(text.split())
    return bool(KEEP.match(words) or ASK.match(words))


def soonest(at: datetime, now: datetime) -> datetime:
    """The next time this day of the year comes. Small models sometimes write a wrong year."""
    try:
        this_year = at.replace(year=now.year)
        return this_year if this_year > now - DAY else at.replace(year=now.year + 1)
    except ValueError:
        return at


def spoken_part(reply: str) -> str:
    """The answer so far, read out of a reply that is still being written."""
    found = SPOKEN.search(reply)
    if found is None:
        return ""
    source = re.sub(r"\\u[0-9a-fA-F]{0,3}\Z", "", found.group(1))
    return json.loads(f'"{source}"', strict=False)


class Assistant(QObject):
    """Answers on its own thread and reports through signals. `answered` gives the final text."""

    answering = Signal(str)
    answered = Signal(str)
    wants_desktop = Signal(str)
    reminded = Signal(str)

    def __init__(self, settings: Settings, memory: Memory) -> None:
        super().__init__()
        self.memory = memory
        self._settings = settings
        self._prompt = resources.files(__package__).joinpath("prompt.md").read_text("utf-8")
        self._exchanges: deque[tuple[str, str]] = deque(maxlen=KEPT_EXCHANGES)
        self._pool = ThreadPoolExecutor(1, "assistant")
        self._stopped = threading.Event()
        self._client = httpx.Client(timeout=TIMEOUT)

    def ask(self, text: str, *, may_use_desktop: bool = True) -> None:
        self._stopped.clear()
        self._pool.submit(self._run, text, may_use_desktop)

    def stop(self) -> None:
        self._stopped.set()

    def close(self) -> None:
        self.stop()
        self._pool.shutdown(wait=False, cancel_futures=True)

    def check_reminders(self) -> None:
        for note in self.memory.due(datetime.now().astimezone()):
            self.memory.forget(note.path)
            self.memory.log(f"Напомнил: {note.text}")
            self.reminded.emit(note.text)

    def recall(self, text: str) -> tuple[str, ...]:
        """Notes a desktop task may need, such as an address the user once gave."""
        hits = [h for h in self.memory.search(text, 2) if not h.note.path.startswith(JOURNAL)]
        return tuple(
            f"note {json.dumps(h.note.title, ensure_ascii=False)}: {h.snippet}" for h in hits
        )

    def _run(self, text: str, may_use_desktop: bool) -> None:  # noqa: FBT001
        saved = False
        try:
            answer, saved = self._answer(text, may_use_desktop)
        except (httpx.HTTPError, ValueError, KeyError, OSError) as error:
            logger.warning("the assistant failed: %r", error)
            answer = FAILED
            if KEEP.match(text) and not saved:
                answer = self._keep_words(text)
        if self._stopped.is_set():
            return
        if answer is None:
            self.wants_desktop.emit(text)
            return
        self._exchanges.append((text, answer))
        if self._settings.journal:
            self.memory.log(f"Я: {text} Ассистент: {answer}")
        self.answered.emit(answer)

    def _keep_words(self, text: str) -> str:
        """A thought the user asked to keep is never lost to a server that is down."""
        try:
            self.memory.remember(INBOX, f"{datetime.now():%Y-%m-%d}", text)
        except (MemoryRefused, OSError) as error:
            return str(error)
        return KEPT_ANYWAY

    def _answer(self, text: str, may_use_desktop: bool) -> tuple[str | None, bool]:  # noqa: FBT001
        saved = False
        messages = self._messages(text)
        for _ in range(MAX_STEPS):
            reply = self._complete(messages)
            if self._stopped.is_set():
                return "", saved
            document = json.loads(reply)
            kind = document["kind"]
            if kind == "say" and not self._claims_too_much(document["text"], text, saved, messages):
                return document["text"], saved
            if kind == "say":
                result = NOT_DONE
            elif kind == "desktop":
                if may_use_desktop:
                    return None, saved
                result = "Действия на экране сейчас недоступны. Ответь словами."
            else:
                try:
                    result = self._act(kind, document, text)
                    saved = saved or kind in ("remember", "remind", "file", "forget")
                except MemoryRefused as error:
                    result = f"Отказ: {error}"
            messages += [
                spoken_before(reply),
                {"role": "user", "content": f"Результат:\n{result}"},
            ]
        return TOO_LONG, saved

    @staticmethod
    def _claims_too_much(answer: str, words: str, saved: bool, messages: list) -> bool:  # noqa: FBT001
        """A small model may say it kept or dropped a note without doing so. It is told so once."""
        results = [message["content"] for message in messages if message["role"] == "user"]
        told = any(NOT_DONE in result for result in results)
        refused = any("Отказ:" in result for result in results)
        return bool((KEEP.match(words) or CHANGE.match(words)) and CLAIMS.search(answer)) and not (
            saved or told or refused
        )

    def _act(self, kind: str, step: dict[str, str], words: str) -> str:
        if kind == "remember":
            body = f"{step['text'].strip()}\n\n> {words.strip()}"
            note = self.memory.remember(step["folder"], step["title"], body)
            return f"Записано в тему «{note.title}»."
        if kind == "file":
            return f"Файл «{self.memory.put_file(step['path'], step['text']).title}» записан."
        if kind == "remind":
            now = datetime.now().astimezone()
            at = datetime.fromisoformat(step["at"]).astimezone()
            if not YEAR.search(words):
                at = soonest(at, now)
            if at <= now:
                return "Это время уже прошло. Выбери будущее время или переспроси."
            title = f"{at:%Y-%m-%d %H-%M} {step['text'][:40]}"
            self.memory.remember(REMINDERS, title, step["text"], due=at.isoformat())
            days = (at.date() - now.date()).days
            day = {0: "сегодня", 1: "завтра"}.get(days, f"{at:%d.%m.%Y}")
            return f"Напоминание поставлено: {day} в {at:%H:%M}."
        if kind == "search":
            return self._hits(step["query"])
        if kind == "read":
            return self.memory.read(step["path"]).text[-NOTE_LIMIT:]
        return f"Убрано в корзину: «{self.memory.forget(step['path']).title}»."

    def _hits(self, query: str) -> str:
        hits = self.memory.search(query)
        return "\n".join(f"{h.note.path}: {h.snippet}" for h in hits) or "Ничего не найдено."

    def _messages(self, text: str) -> list[dict[str, Any]]:
        now = datetime.now().astimezone()
        context = [
            f"Сейчас {now:%Y-%m-%d %H:%M, %A}.",
            "Заметки: " + ("; ".join(self.memory.index()) or "пока пусто"),
            f"Журнал за сегодня, {now:%Y-%m-%d}:",
            *(self.memory.day(now, JOURNAL_LINES) or ["пусто"]),
            f"Журнал за вчера, {now - DAY:%Y-%m-%d}:",
            *(self.memory.day(now - DAY, JOURNAL_LINES) or ["пусто"]),
            "Найдено по словам просьбы:",
            self._hits(text),
            "",
            f"Пользователь сказал: {text}",
        ]
        messages = [{"role": "system", "content": self._prompt}]
        for said, answer in self._exchanges:
            messages.append({"role": "user", "content": said})
            reply = json.dumps({"kind": "say", "text": answer}, ensure_ascii=False)
            messages.append(spoken_before(reply))
        messages.append({"role": "user", "content": "\n".join(context)})
        return messages

    def _complete(self, messages: list[dict[str, Any]]) -> str:
        reply = shown = ""
        mark("assistant_request")
        for delta in self._stream(messages):
            if not reply:
                mark("assistant_first_token")
            reply += delta
            if self._stopped.is_set():
                break
            spoken = spoken_part(reply)
            if spoken != shown:
                shown = spoken
                self.answering.emit(shown)
        return reply

    def _stream(self, messages: list[dict[str, Any]]) -> Iterator[str]:
        body = {
            **self._settings.openai_model_params,
            "model": self._settings.openai_model,
            "input": messages,
            "store": False,
            "stream": True,
            "max_output_tokens": ANSWER_TOKENS,
            "text": FORMAT,
        }
        key = self._settings.openai_api_key.get_secret_value()
        url = f"{self._settings.openai_base_url.rstrip('/')}/responses"
        with self._client.stream(
            "POST", url, json=body, headers={"Authorization": f"Bearer {key}"}
        ) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line.startswith("data:") or line.endswith("[DONE]"):
                    continue
                event = json.loads(line[5:])
                if event.get("type") == "response.output_text.delta":
                    yield event["delta"]
