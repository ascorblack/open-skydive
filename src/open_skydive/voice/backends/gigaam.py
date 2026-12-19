import copy
from typing import Any

import gigaam
import torch

from open_skydive.voice.microphone import SAMPLE_BYTES, SAMPLE_RATE
from open_skydive.voice.transcription import (
    SpeechUpdate,
    StartUtterance,
    TranscriptionError,
    Word,
    decode_samples,
)

CONTEXT_MS = 640
THREADS = 4
HEAD = "e2e"
STREAM_STATE = ("encoder_state", "decoder_states", "_wave", "_samples", "_finished")


def load(model: str) -> StartUtterance:
    torch.set_num_threads(THREADS)
    try:
        weights = gigaam.load_model(model, device="cpu", fp16_encoder=False)
    except Exception as error:
        raise TranscriptionError(f"Cannot load the GigaAM checkpoint {model}: {error}") from error
    heads: Any = getattr(weights, "heads", ())
    if HEAD not in heads:
        raise TranscriptionError(f"The GigaAM model {model} has no {HEAD} head with punctuation")
    _start_stream(weights)
    return lambda utterance_id: GigaAMUtterance(utterance_id, _start_stream(weights))


def _start_stream(weights: Any) -> Any:
    try:
        return gigaam.GigaAMStreaming(weights, future_context_ms=CONTEXT_MS, word_timestamps=True)
    except Exception as error:
        raise TranscriptionError(f"Cannot start a GigaAM stream: {error}") from error


class GigaAMUtterance:
    def __init__(self, utterance_id: int, stream: Any) -> None:
        self._id = utterance_id
        self._stream = stream
        self._offset = 0
        self._revision = 0
        self._words: list[Word] = []

    def advance(self, pcm: bytes, *, final: bool, settled: bool = False) -> SpeechUpdate:
        if len(pcm) < self._offset:
            raise TranscriptionError("GigaAM received a shorter microphone snapshot")
        try:
            if len(pcm) > self._offset:
                samples = decode_samples(memoryview(pcm)[self._offset :])
                self._append(self._stream.transcribe_partial(torch.from_numpy(samples)))
                self._offset = len(pcm)
            if final and self._offset:
                self._append(self._stream.flush())
            tail = self._peek() if settled and self._offset else ()
        except Exception as error:
            raise TranscriptionError(f"GigaAM streaming failed: {error}") from error
        self._revision += 1
        return SpeechUpdate(
            self._id,
            self._revision,
            tuple(self._words),
            tail,
            final,
            self._offset / (SAMPLE_BYTES * SAMPLE_RATE),
        )

    def _peek(self) -> tuple[Word, ...]:
        """Reads the words still held back, on a copy of the stream, so speech can go on."""
        stream = copy.copy(self._stream)
        for name in STREAM_STATE:
            setattr(stream, name, copy.deepcopy(getattr(self._stream, name)))
        return _words(stream.flush())

    def _append(self, result: Any) -> None:
        self._words.extend(_words(result))


def _words(result: Any) -> tuple[Word, ...]:
    return tuple(Word(word.text, word.start, word.end) for word in result[HEAD].words)
