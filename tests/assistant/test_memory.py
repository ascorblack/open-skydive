import os
import time
from datetime import datetime, timedelta

import pytest

from open_skydive.assistant.agent import for_assistant, spoken_part
from open_skydive.assistant.memory import Memory, MemoryRefused


@pytest.fixture
def memory(tmp_path):
    return Memory(tmp_path / "Memory")


def test_a_note_is_found_by_another_form_of_its_words(memory):
    memory.remember("Идеи", "Подкаст про игры", "Записать выпуск о старых квестах с Мишей.")
    memory.remember("Покупки", "Монитор", "Посмотреть монитор на распродаже.")

    hits = memory.search("что я говорил про подкасты?")

    assert [hit.note.path for hit in hits] == ["Идеи/Подкаст про игры.md"]
    assert "квестах" in hits[0].snippet


def test_a_second_thought_on_a_subject_is_added_to_its_note(memory):
    memory.remember("Идеи", "Подкаст", "Первая мысль.")
    note = memory.remember("Идеи", "Подкаст", "Вторая мысль.")

    assert "Первая мысль." in note.text
    assert "Вторая мысль." in note.text


def test_subfolders_and_other_text_files_are_searched_and_indexed(memory):
    memory.remember("Проекты/Сайт", "Цвета", "Основной цвет оранжевый.")
    memory.put_file("Проекты/Сайт/резерв.py", "print('резервная копия')")

    assert memory.search("резервная")[0].note.path == "Проекты/Сайт/резерв.py"
    index = (memory.root / "index.md").read_text("utf-8")
    assert "## Проекты/Сайт" in index
    assert "резерв.py" in index
    assert not any(hit.note.path == "index.md" for hit in memory.search("оранжевый"))


def test_what_is_forgotten_or_replaced_stays_in_the_trash(memory):
    memory.put_file("список.txt", "молоко")
    memory.put_file("список.txt", "хлеб")
    memory.forget("список.txt")

    kept = sorted((memory.root / ".trash").iterdir())
    assert [path.read_text("utf-8").strip() for path in kept] == ["молоко", "хлеб"]
    assert memory.search("хлеб") == []


@pytest.mark.parametrize(
    "path", ["../outside.md", "C:/Windows/x.md", "run.exe", "a/../../outside.md"]
)
def test_nothing_outside_the_folder_is_read(memory, path):
    with pytest.raises(MemoryRefused):
        memory.read(path)


@pytest.mark.parametrize("name", ["..", "CON", "   "])
def test_a_name_windows_cannot_hold_is_refused(memory, name):
    with pytest.raises(MemoryRefused):
        memory.remember("Идеи", name, "текст")


@pytest.mark.parametrize(
    "text",
    ["пароль от почты qwerty123", "пароль от почты: qwerty12345", "ключ sk-abcdefghijklmnop"],
)
def test_secrets_are_refused(memory, text):
    with pytest.raises(MemoryRefused):
        memory.remember("Разное", "Доступ", text)


def test_a_note_the_user_edited_is_read_anew(memory):
    note = memory.remember("Идеи", "Лого", "Синее.")
    path = memory.root / note.path
    path.write_text("Красное лого.", "utf-8")
    os.utime(path, (time.time() + 5, time.time() + 5))

    assert memory.read(note.path).text == "Красное лого."


def test_a_reminder_is_due_once_its_time_has_come(memory):
    now = datetime.now().astimezone()
    memory.remember("reminders", "Позже", "Чай", due=(now + timedelta(hours=1)).isoformat())
    memory.remember("reminders", "Сейчас", "Кофе", due=(now - timedelta(minutes=1)).isoformat())

    assert [note.text for note in memory.due(now)] == ["Кофе"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Запомни, что Вася любит зелёный чай", True),
        ("У меня идея: сделать подкаст", True),
        ("Напомни мне, что я говорил про сайт", True),
        ("Что я вчера делал?", True),
        ("Remind me what I said about the site", True),
        ("Запиши в блокноте список покупок", False),
        ("Напиши Васе привет", False),
        ("Открой калькулятор", False),
    ],
)
def test_memory_requests_are_told_from_desktop_requests(text, expected):
    assert for_assistant(text) is expected


def test_an_answer_is_read_while_it_is_written():
    assert spoken_part('{"kind": "say", "text": "Ты говорил \\"да') == 'Ты говорил "да'
    assert spoken_part('{"kind":"say","text":"a\\u04') == "a"
    assert spoken_part('{"kind":"search","query":"say"}') == ""


def test_the_journal_hides_secrets(memory):
    memory.log("Я: запомни пароль от почты: qwerty12345")

    assert "qwerty" not in next((memory.root / "journal").iterdir()).read_text("utf-8")
