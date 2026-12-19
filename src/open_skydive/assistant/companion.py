"""Joins the assistant with its voice, its answer card and its reminders."""

from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from open_skydive.assistant.agent import Assistant, for_assistant
from open_skydive.assistant.memory import Memory
from open_skydive.panel.overlay import Answer
from open_skydive.settings import Settings
from open_skydive.voice.speaker import Speaker

REMINDER_CHECK_MS = 15_000
SHORTEST_VIEW_MS = 4000
VIEW_MS_PER_CHARACTER = 55


class Companion(QObject):
    wants_desktop = Signal(str)
    speaking = Signal(bool)
    busy = Signal(bool)

    def __init__(self, settings: Settings) -> None:
        super().__init__()
        self._journal = settings.journal
        self.is_hearing: Callable[[], bool] = lambda: False
        self.card = Answer()
        self._assistant = Assistant(settings, Memory(settings.memory_dir.expanduser()))
        self._speaker = Speaker(settings.voice_url, settings.voice) if settings.voice_url else None
        self._linger = QTimer(self)
        self._linger.setSingleShot(True)
        self._linger.timeout.connect(self.card.hide)
        self._reminders = QTimer(self)
        self._reminders.timeout.connect(self._assistant.check_reminders)
        self._reminders.start(REMINDER_CHECK_MS)
        self._assistant.answering.connect(self._follow)
        self._assistant.answered.connect(self._finish)
        self._assistant.reminded.connect(self._remind)
        self._assistant.wants_desktop.connect(self._hand_over)
        if self._speaker is not None:
            self._speaker.speaking.connect(self.speaking)
            self._speaker.speaking.connect(self._show_speaking)

    @property
    def is_speaking(self) -> bool:
        return self._speaker is not None and self._speaker.is_speaking

    @property
    def recall(self) -> Callable[[str], tuple[str, ...]]:
        return self._assistant.recall

    def take(self, text: str) -> bool:
        """Answers when the words are plainly for the assistant and not for the desktop."""
        if not for_assistant(text):
            return False
        self.ask(text)
        return True

    def ask(self, text: str, *, may_use_desktop: bool = True) -> None:
        self.hush()
        self.busy.emit(True)
        self._assistant.ask(text, may_use_desktop=may_use_desktop)

    def say(self, text: str) -> None:
        """Says a result or a question of the desktop task."""
        if text.strip():
            self.hush()
            self._finish(text)

    def log(self, text: str) -> None:
        if self._journal:
            self._assistant.memory.log(text)

    def hush(self) -> bool:
        """Stops the voice and the answer in progress. True when there was one to stop."""
        was_speaking = self.is_speaking
        self._assistant.stop()
        if self._speaker is not None:
            self._speaker.stop()
        self.busy.emit(False)
        return was_speaking

    def close(self) -> None:
        self._reminders.stop()
        self._assistant.close()
        if self._speaker is not None:
            self._speaker.close()
        self.card.close()

    @Slot(str)
    def _follow(self, text: str) -> None:
        self._linger.stop()
        self.card.show(text)
        if self._speaker is not None and not self.is_hearing():
            self._speaker.follow(text)

    @Slot(str)
    def _finish(self, text: str) -> None:
        self.busy.emit(False)
        self.card.show(text)
        self._linger.start(SHORTEST_VIEW_MS + VIEW_MS_PER_CHARACTER * len(text))
        if self._speaker is not None and not self.is_hearing():
            self._speaker.finish(text)

    @Slot(str)
    def _remind(self, text: str) -> None:
        self.say(f"Напоминаю: {text}")

    @Slot(str)
    def _hand_over(self, text: str) -> None:
        self.busy.emit(False)
        self.wants_desktop.emit(text)

    @Slot(bool)
    def _show_speaking(self, speaking: bool) -> None:  # noqa: FBT001
        self.card.set_speaking(speaking)
        if speaking:
            self._linger.stop()
        else:
            self._linger.start(SHORTEST_VIEW_MS)
