import pytest
import Quartz
from PySide6.QtCore import QRectF, Qt

from open_skydive.adapters.mac_mouse import MouseTap, read_mouse_input
from open_skydive.adapters.panel_mouse import (
    MouseButton,
    MouseInput,
    MouseKind,
    PanelShape,
    Route,
    ShapeBoard,
)

OWN_PID = 4242
PANEL = PanelShape(QRectF(100, 0, 600, 120), (QRectF(380, 16, 40, 40),))
BUTTON = (400.0, 36.0)


def mouse_event(event_type, at, button, source_pid, click_state=1):
    event = Quartz.CGEventCreateMouseEvent(None, event_type, at, button)
    Quartz.CGEventSetIntegerValueField(event, Quartz.kCGEventSourceUnixProcessID, source_pid)
    Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, click_state)
    Quartz.CGEventSetFlags(event, Quartz.kCGEventFlagMaskShift)
    return event


def test_a_quartz_event_is_read_with_its_source_button_clicks_and_modifiers():
    event = mouse_event(
        Quartz.kCGEventRightMouseDown, BUTTON, Quartz.kCGMouseButtonRight, OWN_PID, 2
    )

    mouse = read_mouse_input(Quartz.kCGEventRightMouseDown, event, OWN_PID)

    assert mouse == MouseInput(
        MouseKind.PRESS,
        BUTTON[0],
        BUTTON[1],
        from_this_app=True,
        button=MouseButton.RIGHT,
        clicks=2,
        modifiers=Qt.KeyboardModifier.ShiftModifier,
    )
    assert not read_mouse_input(Quartz.kCGEventRightMouseDown, event, OWN_PID + 1).from_this_app


def test_the_tap_drops_a_taken_event_and_hands_it_to_the_panel():
    board = ShapeBoard()
    board.publish(PANEL)
    delivered = []
    tap = MouseTap(OWN_PID, board, lambda *pair: delivered.append(pair), pytest.fail)
    users_press = mouse_event(Quartz.kCGEventLeftMouseDown, BUTTON, Quartz.kCGMouseButtonLeft, 0)
    agents_press = mouse_event(
        Quartz.kCGEventLeftMouseDown, BUTTON, Quartz.kCGMouseButtonLeft, OWN_PID
    )

    assert tap.seen(None, Quartz.kCGEventLeftMouseDown, users_press, None) is None
    assert tap.seen(None, Quartz.kCGEventLeftMouseDown, agents_press, None) is agents_press
    assert [route for _, route in delivered] == [Route.TAKE]


def test_a_tap_that_breaks_on_an_event_passes_it_and_reports_once():
    board = ShapeBoard()
    failures = []
    tap = MouseTap(OWN_PID, board, lambda *pair: None, failures.append)
    tap.board = None
    press = mouse_event(Quartz.kCGEventLeftMouseDown, BUTTON, Quartz.kCGMouseButtonLeft, 0)

    assert tap.seen(None, Quartz.kCGEventLeftMouseDown, press, None) is press
    assert tap.seen(None, Quartz.kCGEventLeftMouseDown, press, None) is press
    assert len(failures) == 1
