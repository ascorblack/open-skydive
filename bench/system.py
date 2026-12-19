"""Measures the planner without touching the screen: one request per command on a drawn window.

The image is bench/lab.py drawn off screen. The list of controls is the one UI Automation gives.
"""

import argparse
import base64
import json
import os
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

import httpx

from open_skydive.agent.compact import COMPACT_FORMAT, PROMPT
from open_skydive.agent.reply import load_prompt, parse_reply
from open_skydive.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "runtime/bench"
PLACES = {
    "Сохранить": (130, 75),
    "Отмена": (375, 75),
    "Синяя": (375, 160),
    "Красная": (620, 160),
    "Имя": (530, 245),
    "Поиск": (530, 300),
    "Тёмная тема": (70, 790),
    "Город": (300, 790),
}
KINDS = {"Имя": "edit", "Поиск": "edit", "Тёмная тема": "checkbox", "Город": "combo"}
COMMANDS = {
    "Нажми на синюю кнопку.": "Синяя",
    "Нажми на синюю, нет, точнее, на красную кнопку.": "Красная",
    "Напиши в поле имя слово Анна.": "Имя",
    "Введи в поиск погода и нажми Enter.": "Поиск",
    "Включи тёмную тему.": "Тёмная тема",
    "Type hello into the search field.": "Поиск",
    "Выбери город Казань.": "Город",
    "Мне больше ничего не нужно, отмени это окно.": "Отмена",
}
ACTION = re.compile(r'"actions":\[\{.*?"plan_item_id":"\w+"\}')


def frame() -> str:
    image = WORK / "lab.jpg"
    command = [sys.executable, str(ROOT / "bench/lab.py"), str(WORK / "drawn.json"), str(image)]
    subprocess.run(command, check=True, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    return "data:image/jpeg;base64," + base64.b64encode(image.read_bytes()).decode()


def ask(client: httpx.Client, settings: Settings, image: str, said: str) -> dict:
    listed = "\n".join(
        f'{KINDS.get(name, "button")} "{name}" {x},{y}' for name, (x, y) in PLACES.items()
    )
    state = f"pointer: ready\nbatch: no batch runs\nplaying: nothing\nelements:\n{listed}"
    content = [
        {"type": "input_image", "image_url": image},
        {"type": "input_text", "text": state},
    ]
    body = {
        **settings.openai_model_params,
        "model": settings.openai_model,
        "input": [
            {"role": "system", "content": load_prompt(PROMPT)},
            {"role": "user", "content": f"Instruction 1: {said}"},
            {"role": "user", "content": content},
        ],
        "stream": True,
        "store": False,
        "text": COMPACT_FORMAT,
    }
    started = time.perf_counter()
    first = action = None
    text = ""
    url = f"{settings.openai_base_url.rstrip('/')}/responses"
    with client.stream("POST", url, json=body) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if not line.startswith("data:") or line.endswith("[DONE]"):
                continue
            event = json.loads(line[5:])
            if event.get("type") != "response.output_text.delta":
                continue
            now = time.perf_counter() - started
            first = first or now
            text += event["delta"]
            if action is None and ACTION.search(text):
                action = now
    return {"first": first, "action": action, "total": time.perf_counter() - started, "text": text}


def right(text: str, target: str) -> bool:
    try:
        reply = parse_reply(text)
    except ValueError:
        return False
    actions = getattr(reply, "actions", [])
    places = [(a.x, a.y) for a in actions if hasattr(a, "x")]
    return PLACES[target] in places


def percentiles(values: list[float]) -> dict[str, int]:
    cuts = statistics.quantiles(values, n=100, method="inclusive")
    return {f"p{p}": round(cuts[p - 1] * 1000) for p in (50, 90, 95, 99)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=5)
    args = parser.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    settings = Settings.load()
    image = frame()
    rows = []
    with httpx.Client(timeout=120) as client:
        ask(client, settings, image, "Привет.")
        for _ in range(args.repeat):
            for said, target in COMMANDS.items():
                row = ask(client, settings, image, said)
                rows.append({"said": said, "right": right(row["text"], target), **row})
    summary = {
        "model": settings.openai_model,
        "requests": len(rows),
        "right": sum(row["right"] for row in rows),
        "first_token_ms": percentiles([row["first"] for row in rows]),
        "first_action_ms": percentiles([row["action"] for row in rows if row["action"]]),
        "total_ms": percentiles([row["total"] for row in rows]),
        "wrong": sorted({row["said"] for row in rows if not row["right"]}),
    }
    name = re.sub(r"\W+", "-", settings.openai_model)
    out = WORK / f"planner_{name}.json"
    out.write_text(json.dumps({**summary, "rows": rows}, ensure_ascii=False, indent=1), "utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
