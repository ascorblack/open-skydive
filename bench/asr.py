"""Streams the bench phrases through GigaAM and times every packet."""

import argparse
import json
import re
import time
import wave
from pathlib import Path

import gigaam
import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
RATE = 16000


def samples_of(path: Path) -> np.ndarray:
    with wave.open(str(path)) as sound:
        return np.frombuffer(sound.readframes(sound.getnframes()), "<i2").astype("f4") / 32768


def trimmed(audio: np.ndarray) -> np.ndarray:
    loud = np.flatnonzero(np.abs(audio) > 0.01)
    return audio[max(loud[0] - 1600, 0) : loud[-1] + 1600]


def plain(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower().replace("ё", "е"))


def word_errors(expected: list[str], heard: list[str]) -> int:
    row = list(range(len(heard) + 1))
    for i, want in enumerate(expected, 1):
        before, row[0] = row[0], i
        for j, got in enumerate(heard, 1):
            before, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, before + (want != got))
    return row[-1]


def percentile(values: list[float], share: float) -> float:
    return round(float(np.percentile(values, share)) * 1000, 1)


def measure(model, device: str, context: int, packet_ms: int, phrases, *, show: bool) -> dict:
    packets, flushes, errors, words, audio_s, busy_s = [], [], 0, 0, 0.0, 0.0
    for phrase in phrases:
        audio = trimmed(samples_of(ROOT / "runtime/bench/audio" / f"{phrase['id']}.wav"))
        stream = gigaam.GigaAMStreaming(model, future_context_ms=context, word_timestamps=True)
        text = ""
        for start in range(0, len(audio), RATE * packet_ms // 1000):
            part = torch.from_numpy(audio[start : start + RATE * packet_ms // 1000].copy())
            began = time.perf_counter()
            text += stream.transcribe_partial(part)["e2e"].text
            packets.append(time.perf_counter() - began)
        began = time.perf_counter()
        text += stream.flush()["e2e"].text
        if device == "cuda":
            torch.cuda.synchronize()
        flushes.append(time.perf_counter() - began)
        audio_s += len(audio) / RATE
        want, got = plain(phrase["text"]), plain(text)
        errors += word_errors(want, got)
        words += len(want)
        if show:
            print(f"  {phrase['id']:<14}{text}")
    busy_s = sum(packets) + sum(flushes)
    return {
        "device": device,
        "context_ms": context,
        "packet_ms": packet_ms,
        "threads": torch.get_num_threads(),
        "wer": round(errors / words, 3),
        "rtf": round(busy_s / audio_s, 3),
        "packet_p50_ms": percentile(packets, 50),
        "packet_p95_ms": percentile(packets, 95),
        "flush_p50_ms": percentile(flushes, 50),
        "flush_p95_ms": percentile(flushes, 95),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--contexts", type=int, nargs="+", default=[160, 320, 640])
    parser.add_argument("--packets", type=int, nargs="+", default=[160])
    parser.add_argument("--threads", type=int, nargs="+", default=[4])
    parser.add_argument("--show", action="store_true")
    args = parser.parse_args()
    phrases = json.loads((ROOT / "bench/phrases.json").read_text("utf-8"))
    model = gigaam.load_model("v4_rnnt", device=args.device, fp16_encoder=args.device == "cuda")
    for threads in args.threads:
        torch.set_num_threads(threads)
        measure(model, args.device, args.contexts[0], 160, phrases[:2], show=False)
        for context in args.contexts:
            for packet in args.packets:
                row = measure(model, args.device, context, packet, phrases, show=args.show)
                print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
