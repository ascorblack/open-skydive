"""Says the assistant's words aloud, sentence by sentence while they are still being written."""

import logging
import queue
import re
import threading

import httpx
from PySide6.QtCore import QObject, QTimer, Signal, Slot
from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices

from open_skydive.timing import mark

logger = logging.getLogger(__name__)

SAMPLE_RATE = 24_000
SAMPLE_BYTES = 2
BUFFER_S = 0.4
FEED_MS = 20
TIMEOUT = httpx.Timeout(30, connect=2)
SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|\n+")
OPENING_BREAK = re.compile(r"(?<=[,;:—])\s+")
OPENING_LENGTH = 60
SHORTEST = 12


def split_ready(text: str, *, final: bool, opening: bool) -> tuple[list[str], str]:
    """The sentences that are complete, and what is still being written.

    The very first piece may end at a comma, because the user waits for it in silence.
    """
    ready: list[str] = []
    rest = text
    while found := next((m for m in SENTENCE_END.finditer(rest) if m.start() >= SHORTEST), None):
        ready.append(rest[: found.start()].strip())
        rest = rest[found.end() :]
    if opening and not ready and len(rest) > OPENING_LENGTH:
        breaks = [m for m in OPENING_BREAK.finditer(rest) if m.start() >= SHORTEST]
        if breaks:
            ready.append(rest[: breaks[-1].start()].strip())
            rest = rest[breaks[-1].end() :]
    if final and rest.strip():
        ready.append(rest.strip())
        rest = ""
    return ready, rest


class Speaker(QObject):
    """`speaking` is true from the first sentence until the last sample was played."""

    speaking = Signal(bool)
    _arrived = Signal(int, bytes)
    _rendered = Signal(int)

    def __init__(self, url: str, voice: str) -> None:
        super().__init__()
        self._url = f"{url.rstrip('/')}/speak"
        self._voice = voice
        self._turn = 0
        self._taken = 0
        self._waiting = 0
        self._ended = True
        self._active = False
        self._pcm = bytearray()
        self._sentences: queue.Queue[tuple[int, str] | None] = queue.Queue()
        self._sink: QAudioSink | None = None
        self._output = None
        self._timer = QTimer(self)
        self._timer.setInterval(FEED_MS)
        self._timer.timeout.connect(self._feed)
        self._arrived.connect(self._take)
        self._rendered.connect(self._finish_sentence)
        threading.Thread(target=self._render, name="speaker", daemon=True).start()

    @property
    def is_speaking(self) -> bool:
        return self._active

    @Slot(str)
    def follow(self, text: str) -> None:
        """Takes the whole answer as written so far."""
        self._queue(text, final=False)

    @Slot(str)
    def finish(self, text: str) -> None:
        """Takes the finished answer and speaks what is left of it."""
        self._queue(text, final=True)
        self._taken = 0
        self._ended = True

    def say(self, text: str) -> None:
        self.stop()
        self.finish(text)

    def stop(self) -> None:
        self._turn += 1
        self._taken = 0
        self._waiting = 0
        self._ended = True
        self._pcm.clear()
        self._quiet()

    def close(self) -> None:
        self.stop()
        self._sentences.put(None)

    def _queue(self, text: str, *, final: bool) -> None:
        if self._ended and not final and self._taken == 0:
            self.stop()
        self._ended = False
        ready, rest = split_ready(text[self._taken :], final=final, opening=self._taken == 0)
        self._taken = len(text) - len(rest)
        for sentence in ready:
            self._waiting += 1
            self._sentences.put((self._turn, sentence))
        if ready and not self._active:
            self._active = True
            self.speaking.emit(True)
            self._timer.start()

    def _render(self) -> None:
        with httpx.Client(timeout=TIMEOUT) as client:
            while (item := self._sentences.get()) is not None:
                turn, sentence = item
                if turn != self._turn:
                    continue
                try:
                    body = {"text": sentence, "voice": self._voice}
                    with client.stream("POST", self._url, json=body) as response:
                        response.raise_for_status()
                        for chunk in response.iter_bytes():
                            if turn != self._turn:
                                break
                            self._arrived.emit(turn, chunk)
                except httpx.HTTPError as error:
                    logger.warning("the voice server failed: %r", error)
                self._rendered.emit(turn)

    @Slot(int, bytes)
    def _take(self, turn: int, pcm: bytes) -> None:
        if turn != self._turn:
            return
        if self._sink is None:
            self._open()
        self._pcm += pcm
        self._feed()

    @Slot(int)
    def _finish_sentence(self, turn: int) -> None:
        if turn == self._turn:
            self._waiting -= 1

    def _open(self) -> None:
        mark("voice_start")
        audio = QAudioFormat()
        audio.setSampleRate(SAMPLE_RATE)
        audio.setChannelCount(1)
        audio.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        self._sink = QAudioSink(QMediaDevices.defaultAudioOutput(), audio, self)
        self._sink.setBufferSize(int(SAMPLE_RATE * SAMPLE_BYTES * BUFFER_S))
        self._output = self._sink.start()

    def _feed(self) -> None:
        if self._sink is not None and self._output is not None and self._pcm:
            count = min(self._sink.bytesFree(), len(self._pcm)) // SAMPLE_BYTES * SAMPLE_BYTES
            if count:
                written = self._output.write(bytes(self._pcm[:count]))
                del self._pcm[: max(written, 0)]
        played = self._sink is None or self._sink.state() != QAudio.State.ActiveState
        if not self._pcm and self._waiting <= 0 and self._ended and played:
            self._quiet()

    def _quiet(self) -> None:
        self._timer.stop()
        if self._sink is not None:
            self._sink.reset()
            self._sink.deleteLater()
            self._sink = self._output = None
        if self._active:
            self._active = False
            self.speaking.emit(False)
