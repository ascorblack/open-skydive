"""Compares the voices of the local voice server: delay, speed and how well the words are heard."""

import json
import statistics
import time
import wave
from pathlib import Path

import httpx
import numpy as np
from asr import plain, word_errors

from open_skydive.voice.backends import load_backend

URL = "http://127.0.0.1:8092"
RATE = 24_000
OUT = Path(__file__).resolve().parents[1] / "runtime/bench/voices"
TEXTS = (
    "Записал. Ты хотел сделать подкаст про старые игры вместе с Мишей.",
    "Вчера вечером ты просил напомнить про счёт за интернет, его нужно оплатить до пятницы.",
    "В заметках ничего про это нет. Хочешь, я поищу другими словами?",
    "I saved the idea. You wanted to call Alice about the new website on Monday.",
)


def transcribe(start, samples: np.ndarray) -> str:
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes() + bytes(16_000)
    return start(0).advance(pcm, final=True).text


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    backend = load_backend("gigaam", "v4_rnnt")
    for voice in httpx.get(URL).json()["voices"]:
        wrong = total = 0
        first, speed = [], []
        for number, text in enumerate(TEXTS):
            started = time.perf_counter()
            pcm, began = b"", 0.0
            with httpx.stream(
                "POST", f"{URL}/speak", json={"text": text, "voice": voice}, timeout=60
            ) as response:
                for chunk in response.iter_bytes():
                    began = began or time.perf_counter() - started
                    pcm += chunk
            seconds = len(pcm) / 2 / RATE
            first.append(began * 1000)
            speed.append(seconds / (time.perf_counter() - started))
            with wave.open(str(OUT / f"{voice}_{number}.wav"), "wb") as sound:
                sound.setparams((1, 2, RATE, 0, "NONE", ""))
                sound.writeframes(pcm)
            samples = np.frombuffer(pcm, "<i2").astype(np.float32) / 32768
            at = np.arange(0, len(samples) - 1, RATE / 16_000)
            heard = transcribe(backend, np.interp(at, np.arange(len(samples)), samples))
            wrong += word_errors(plain(text), plain(heard))
            total += len(plain(text))
        print(
            json.dumps(
                {
                    "voice": voice,
                    "wer": round(wrong / total, 3),
                    "first_ms": round(statistics.median(first)),
                    "realtime": round(statistics.median(speed), 2),
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
