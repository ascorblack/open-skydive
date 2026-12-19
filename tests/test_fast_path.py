from contextlib import nullcontext

import pytest

from open_skydive.elements import Element, find_element, risky
from open_skydive.fast_path import ClickLabel, FastPath, Keys, OpenApp, Stop, certain, match


class FakeHost:
    def __init__(self, *elements):
        self.elements = elements
        self.did = []
        self.takes_presses = False

    def read_elements(self):
        return self.elements

    def press(self, element):
        if not self.takes_presses:
            return False
        self.did.append(("press", element.label))
        return True

    def require_input_allowed(self):
        pass

    def borrowed_cursor(self):
        return nullcontext()

    def input_desktop(self):
        return self

    def click(self, point, button, count, stopped):
        self.did.append(("click", point.x, point.y))

    def press_keys(self, keys, stopped):
        self.did.append(tuple(keys))

    def release_all(self):
        self.did.append("released")

    def open_app(self, name):
        self.did.append(("open", name))
        return True


SAVE = Element("button", "Сохранить", 40, 50)
SEND = Element("button", "Отправить", 90, 50)


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Сохрани файл.", Keys),
        ("Save the file", Keys),
        ("Пожалуйста, открой калькулятор", OpenApp),
        ("Нажми кнопку «Отмена»", ClickLabel),
        ("Стоп", Stop),
        ("Напиши Васе привет", type(None)),
        ("Нажми сохранить, нет, отмена", type(None)),
        ("Запиши в блокноте молоко", type(None)),
    ],
)
def test_spoken_commands_in_both_languages(text, kind):
    assert isinstance(match(text), kind)


def test_a_click_waits_for_the_end_of_the_sentence():
    assert certain(match("Сохрани файл"))
    assert not certain(match("Нажми сохранить"))


def test_a_named_button_is_clicked_at_its_place():
    host = FakeHost(SAVE, SEND)

    assert FastPath(host).run(ClickLabel("сохранить"))
    assert host.did == [("click", 40, 50)]


def test_a_button_that_takes_a_press_leaves_the_cursor_alone():
    host = FakeHost(SAVE)
    host.takes_presses = True

    assert FastPath(host).run(ClickLabel("сохранить"))
    assert host.did == [("press", "Сохранить")]


def test_a_tab_is_a_control_and_not_an_app():
    assert match("Открой вкладку «Список»") == ClickLabel("список")


def test_a_button_that_sends_is_left_to_the_planner_which_asks():
    host = FakeHost(SAVE, SEND)

    assert not FastPath(host).run(ClickLabel("отправить"))
    assert host.did == []


def test_two_buttons_of_one_name_are_left_to_the_planner():
    twins = (SAVE, Element("button", "Сохранить", 400, 500))

    assert find_element(twins, "сохранить") is None


def test_keys_are_released_after_a_failure():
    host = FakeHost()
    host.press_keys = lambda keys, stopped: 1 / 0

    with pytest.raises(ZeroDivisionError):
        FastPath(host).run(match("Сохрани файл"))
    assert host.did == ["released"]


@pytest.mark.parametrize("label", ["Отправить", "Удалить всё", "Buy now", "Delete"])
def test_labels_that_cannot_be_undone_are_risky(label):
    assert risky(label)
