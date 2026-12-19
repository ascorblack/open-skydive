from types import SimpleNamespace

import pytest
from dexter_client import Click, ScreenPoint

from open_skydive.agent.compact import COMPACT_SCHEMA
from open_skydive.agent.reply import parse_reply, reply_schema
from open_skydive.desktop import Desktop, HostInput, named_target
from open_skydive.elements import TEXT, Element

SAVE = Element("button", "Save", 100, 200)
CAPTION = Element(TEXT, "Name", 300, 200)


def clicked(x, y, button="left", count=1):
    return HostInput(None, Click(ScreenPoint(x, y), button, count, id="a"), id="a")


def test_a_left_click_on_a_listed_control_presses_that_control():
    assert named_target(clicked(102, 199), lambda: (SAVE, CAPTION)).element == SAVE


@pytest.mark.parametrize(
    "click",
    [clicked(120, 200), clicked(100, 200, "right"), clicked(100, 200, count=2), clicked(300, 200)],
)
def test_any_other_click_stays_a_click(click):
    assert named_target(click, lambda: (SAVE, CAPTION)).element is None


def test_only_the_compact_profile_offers_the_window_switch():
    assert '"switch"' not in str(reply_schema()).replace("'", '"')
    assert "'switch'" in str(COMPACT_SCHEMA)
    reply = parse_reply(
        '{"kind":"submit","plan":[{"id":"g1","instruction_ids":[1],"item":"a","done":false}],'
        '"actions":[{"id":"a1","tool":"switch","title":"Notes","plan_item_id":"g1"}]}'
    )
    assert reply.actions[0].title == "Notes"


@pytest.mark.parametrize(("front", "moves"), [("left", False), ("right", True)])
def test_an_idle_desktop_follows_the_front_window_to_its_display(monkeypatch, front, moves):
    calls = []
    desktop = Desktop(None, None, 3.0, 1.0, 4, 3, 1.0, trace_dir=None)
    desktop.host = SimpleNamespace(front_display=lambda: front)
    desktop.session = SimpleNamespace(
        live=lambda: True,
        displays=lambda: ["left"],
        report=lambda wait_s: SimpleNamespace(events=("missed",)),
        close=lambda: calls.append("close"),
    )
    monkeypatch.setattr(desktop, "batch_finished", lambda: True)
    monkeypatch.setattr(desktop, "connect", lambda: calls.append("connect"))

    desktop.follow_front_display()

    assert calls == (["close", "connect"] if moves else [])
    assert list(desktop.unread_events) == (["missed"] if moves else [])
