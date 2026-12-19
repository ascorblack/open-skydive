"""Speaks text with Qwen3-TTS. POST /speak {"text", "voice"} streams 16-bit mono PCM at 24 kHz.

It listens on this computer only. One sentence is spoken at a time. Closing the connection stops
the voice within one chunk.
"""

import argparse
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import torch
from faster_qwen3_tts import FasterQwen3TTS

logger = logging.getLogger("tts")

MODEL = "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice"
SAMPLE_RATE = 24_000
CHUNK_STEPS = 4
MAX_CHARACTERS = 600
MAX_BODY = 10_000
STEPS_PER_CHARACTER = 3
SPARE_STEPS = 40


def language_of(text: str) -> str:
    cyrillic = sum("а" <= c <= "я" or c == "ё" for c in text.lower())
    latin = sum("a" <= c <= "z" for c in text.lower())
    return "Russian" if cyrillic * 2 >= latin else "English"


class Voice:
    def __init__(self, name: str) -> None:
        self.name = name
        self.lock = threading.Lock()
        self.model = FasterQwen3TTS.from_pretrained(MODEL, device="cuda", dtype=torch.bfloat16)
        self.voices = {v.lower() for v in self.model.model.get_supported_speakers()}
        for text in ("Привет, я готов помогать.", "Hello, I am ready to help."):
            for _ in self.speak(text, name):
                pass

    def speak(self, text: str, voice: str):
        with self.lock, torch.inference_mode():
            for audio, rate, _ in self.model.generate_custom_voice_streaming(
                text=text,
                speaker=voice,
                language=language_of(text),
                chunk_size=CHUNK_STEPS,
                # A cap keeps a sentence the model cannot end from talking on.
                max_new_tokens=SPARE_STEPS + STEPS_PER_CHARACTER * len(text),
            ):
                if rate != SAMPLE_RATE:
                    raise RuntimeError(f"the model speaks at {rate} Hz")
                yield (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    voice: Voice

    def do_GET(self) -> None:
        self._json(200, {"model": MODEL, "voices": sorted(self.voice.voices)})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        if self.path != "/speak" or not 0 < length <= MAX_BODY:
            self._json(404, {"error": "POST /speak"})
            return
        try:
            body = json.loads(self.rfile.read(length))
            text = str(body["text"]).strip()[:MAX_CHARACTERS]
            voice = str(body.get("voice") or self.voice.name).lower()
        except (ValueError, KeyError, TypeError):
            self._json(400, {"error": "text is missing"})
            return
        if not text or voice not in self.voice.voices:
            self._json(400, {"error": "empty text or unknown voice"})
            return
        self.send_response(200)
        self.send_header("Content-Type", "audio/pcm")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            for chunk in self.voice.speak(text, voice):
                self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
            self.wfile.write(b"0\r\n\r\n")
        except OSError:
            self.close_connection = True

    def _json(self, status: int, document: dict) -> None:
        body = json.dumps(document).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:
        logger.debug(format, *args)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8092)
    parser.add_argument("--voice", default="serena")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    Handler.voice = Voice(args.voice)
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        logger.info("ready on 127.0.0.1:%d with %s", args.port, sorted(Handler.voice.voices))
        server.serve_forever()


if __name__ == "__main__":
    main()
