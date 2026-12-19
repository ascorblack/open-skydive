from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import threading
from collections.abc import Callable, Generator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, replace
from functools import cache, cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Literal, Protocol, get_args

from dexter_client import (
    DEFAULT_TAKEOVER_S as TAKEOVER_S,
)
from dexter_client import (
    Action,
    Adapter,
    Batch,
    BatchEnded,
    BatchHeld,
    BatchStatus,
    CaptureRestarted,
    Change,
    Click,
    DexterSession,
    Drag,
    EditResult,
    Ended,
    EndRule,
    Event,
    Frame,
    ImageLimits,
    Key,
    LinkLoss,
    Move,
    Phase,
    Pointer,
    PointerEnd,
    PointerFailed,
    Rect,
    Refusal,
    RefusalReason,
    Report,
    ScreenPoint,
    Scroll,
    ServerAddress,
    SessionState,
    StaleFrame,
    StateChanged,
    StepEnded,
    StepsNotPlayed,
    StepStatus,
    Type,
    Wait,
    WindowInfo,
    frame_place,
    open_session,
    pointer_outcome,
)
from pydantic import BaseModel

from open_skydive.agent.compact import GRID
from open_skydive.agent.reply import DesktopAction, Edit
from open_skydive.elements import TEXT, Element, find_element, risky

if TYPE_CHECKING:
    from open_skydive.agent.reply import Look, Submit

logger = logging.getLogger(__name__)

GATE_POLL_S = 0.05
PLAIN_CLICK = re.compile(r'(?:Left-)?Click (?:on )?(?:the )?"([^"]+)"', re.IGNORECASE)
CONFIRM_STEP = "«{}»?"
SAME_TARGET_POINTS = 60
SAME_ROW_POINTS = 14
GRID_ERROR_POINTS = 4
"""How far a place may move when it is written on the 0 to 1000 grid and read back."""
PRESSED_KINDS = frozenset({"button", "menu", "link"})
BATCH_ENDED_DURING_CHECK = "The batch ended during the check. Verify the current screen."
HELD_DURING_REPLY = "The batch is held at {}. Nothing after it was added. Check the current screen."
TYPING_PAUSE = "the user typing"
QUESTION_PAUSE = "an answer to the question"
APPROVED = "approved"
REJECTED = "rejected"
POINTER_READY = "ready"
CANCELLED = "cancelled"
MAX_ELEMENTS = 80
MAX_TITLES = 8
COMPACT_IMAGE = ImageLimits(shown_side=1, max_side=1600, max_tokens=900, token_side=32)
IMAGE_TOKEN_SIDE = 28
IMAGE_MAX_SIDE = 2576
IMAGE_MAX_TOKENS = 4784
REFUSAL_REASONS = {
    RefusalReason.PLAYING: "it is playing now",
    RefusalReason.ENDED: "it already ended",
}
StepState = Literal["queued", "playing", "done", "failed", "stopped"]
ENDED_STATES: dict[StepStatus, StepState] = {
    StepStatus.DONE: "done",
    StepStatus.FAILED: "failed",
    StepStatus.STOPPED: "stopped",
}


EVENT_TEXT: dict[type[Event], Callable[[Any], str]] = {
    StateChanged: lambda event: event.state.shown(),
    CaptureRestarted: lambda event: event.restart.shown(),
    StepsNotPlayed: lambda event: f"queued steps did not play: {', '.join(event.ids)}",
}


def tool_of(model: type[BaseModel]) -> str:
    return get_args(model.model_fields["tool"].annotation)[0]


class ActionRefused(ValueError):
    pass


@contextmanager
def refusing_bad_actions() -> Generator[None]:
    try:
        yield
    except ValueError as error:
        raise ActionRefused(f"Nothing ran. {error}") from error


class ApprovalStale(Exception):
    pass


class ConfirmDeclined(Exception):
    pass


class Gate:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.decided = threading.Event()
        self.verdict: str | None = None

    def decide(self, verdict: str) -> None:
        with self.lock:
            if self.verdict is not None:
                raise ApprovalStale(f"the request is already {self.verdict}")
            self.verdict = verdict
            self.decided.set()

    def cancel(self) -> None:
        with self.lock:
            if self.verdict is None:
                self.verdict = CANCELLED
                self.decided.set()

    def require_waiting(self) -> None:
        with self.lock:
            if self.verdict is not None:
                raise ApprovalStale(f"the request is already {self.verdict}")

    def waiting(self) -> bool:
        with self.lock:
            return self.verdict is None

    def wait(self, stopped: threading.Event) -> str:
        while not self.decided.wait(GATE_POLL_S):
            if stopped.is_set():
                self.cancel()
        with self.lock:
            return str(self.verdict)


@dataclass(frozen=True)
class ConfirmedAction(Action):
    question: str
    effect: str
    action: Action
    gate: Gate
    tool: ClassVar[str] = "confirm"

    def run(self, controls, stopped: threading.Event) -> object:
        verdict = self.gate.wait(stopped)
        if verdict != APPROVED:
            raise ConfirmDeclined(f"the user did not approve: {self.question}")
        if stopped.is_set():
            raise ConfirmDeclined(f"the batch stopped before it ran: {self.question}")
        return self.action.run(controls, stopped)


@dataclass(frozen=True)
class ConfirmRequest:
    step_id: str
    question: str
    effect: str
    display: Rect
    action: ConfirmedAction


@dataclass(frozen=True)
class BatchStep:
    id: str
    label: str
    state: StepState
    at: ScreenPoint | None = None


@dataclass(frozen=True)
class PointerProblem:
    phase: Phase
    text: str


@dataclass(frozen=True)
class Observation:
    fetch_frame: Callable[[], Frame]
    display: Rect
    running: bool
    active: str | None
    pending: tuple[str, ...]
    held: str | None
    held_failures: int
    results: tuple[str, ...]
    refusals: tuple[str, ...]
    playing_line: str
    queued_lines: tuple[str, ...]
    pointer: str
    pointer_problem: PointerProblem | None = None
    confirming: ConfirmRequest | None = None
    steps: tuple[BatchStep, ...] = ()
    windows: tuple[WindowInfo, ...] = ()
    batch_size: int = 0
    fetch_elements: Callable[[], tuple[Element, ...]] = tuple
    grid: int | None = None

    @cached_property
    def elements(self) -> tuple[Element, ...]:
        return self.fetch_elements()

    @property
    def element_lines(self) -> tuple[str, ...]:
        """The controls on the frame, each with the x and y a click on it needs."""
        rect = self.frame.rect
        width, height = (
            (self.grid, self.grid) if self.grid else (self.frame.width, self.frame.height)
        )
        lines = [
            f"{e.kind} {json.dumps(e.label, ensure_ascii=False)} "
            f"{(e.x - rect.x) * width // rect.w},{(e.y - rect.y) * height // rect.h}"
            for e in self.elements
            if self.frame.covers(ScreenPoint(e.x, e.y))
        ]
        return ("elements:", *lines[:MAX_ELEMENTS]) if lines else ()

    @property
    def pointer_ready(self) -> bool:
        return self.pointer == POINTER_READY

    @cached_property
    def frame(self) -> Frame:
        return self.fetch_frame()

    def capture(self) -> Frame:
        return self.frame

    @property
    def jpeg(self) -> bytes:
        return self.frame.jpeg

    @property
    def key(self) -> str:
        confirming = None
        if self.confirming is not None:
            confirming = [self.confirming.step_id, self.confirming.question]
        parts = [
            hashlib.sha256(self.jpeg).hexdigest(),
            self.running,
            self.active,
            list(self.pending),
            [(w.id, w.label, w.rect.to_map()) for w in self.windows],
            self.held,
            list(self.queued_lines),
            self.pointer,
            [[step.id, step.label, step.state] for step in self.steps],
            confirming,
        ]
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()

    @property
    def state(self) -> str:
        lines = [
            f"pointer: {self.pointer}",
            f"batch: {self.batch_line()}",
            f"playing: {self.playing_line}",
        ]
        lines += [f"queued: {line}" for line in self.queued_lines]
        if self.confirming is not None:
            lines.append(
                f"waiting for the user to approve {self.confirming.step_id}: "
                f"{self.confirming.question} Effect if approved: {self.confirming.effect}"
            )
        lines += [f"result: {line}" for line in self.results]
        lines += [f"refused: {line}" for line in self.refusals]
        if self.grid:
            return "\n".join([*lines, *self.window_lines()])
        area = self.frame.rect
        shown = (
            "the whole screen"
            if area == self.display
            else f"only the area {area.w}x{area.h} points at ({area.x}, {area.y}), enlarged"
        )
        lines.append(
            f"frame: {self.frame.width}x{self.frame.height} pixels, {shown}. x and y of click, "
            "drag, move and scroll are pixels of this frame"
        )
        lines.extend(
            f"window {w.id}: {json.dumps(w.label, ensure_ascii=False)} at {w.rect}"
            for w in self.windows
        )
        return "\n".join(lines)

    def window_lines(self) -> list[str]:
        """Titles only. A small model gets the front window as its screenshot."""
        titles = [json.dumps(w.label, ensure_ascii=False) for w in self.windows]
        return [f"open windows: {', '.join(titles[:MAX_TITLES])}"] if titles else []

    def batch_line(self) -> str:
        if self.held is not None:
            failed = f", which failed {self.held_failures} times" if self.held_failures > 1 else ""
            return f"held at {self.held}{failed}. Rewrite it, remove it or stop the batch"
        return "running" if self.running else "none running"


ACTION_TEXT = {
    "pointer": lambda a: f"pointer {a.instruction!r}",
    "click": lambda a: f"click {a.button} x{a.count} at ({a.x}, {a.y})",
    "drag": lambda a: f"drag from ({a.x}, {a.y}) to ({a.to_x}, {a.to_y})",
    "move": lambda a: f"move to ({a.x}, {a.y})",
    "scroll": lambda a: f"scroll {a.notches} notches at ({a.x}, {a.y})",
    "type": lambda a: f"type {a.text!r}",
    "press_key": lambda a: f"press_key {'+'.join(a.keys)}",
    "wait": lambda a: f"wait {a.seconds:g} s",
    "switch": lambda a: f"switch to {a.title!r}",
    "confirm": lambda a: f"confirm {a.question!r}, then {describe_action(a.action)}",
}


STEP_LABELS = {
    "pointer": lambda a: a.instruction,
    "click": lambda a: (
        f"{'Right-click' if a.button == 'right' else 'Click'} at {a.x}, {a.y}"
        + (f" {a.count} times" if a.count > 1 else "")
    ),
    "drag": lambda a: f"Drag from {a.x}, {a.y} to {a.to_x}, {a.to_y}",
    "move": lambda a: f"Move the pointer to {a.x}, {a.y}",
    "scroll": lambda a: f"Scroll {'down' if a.notches < 0 else 'up'} at {a.x}, {a.y}",
    "type": lambda a: f'Type "{a.text}"',
    "press_key": lambda a: "Press " + " + ".join(a.keys),
    "wait": lambda a: f"Wait {a.seconds:g} s",
    "switch": lambda a: f"Switch to {a.title}",
    "confirm": lambda a: step_label(a.action),
}


def step_label(action: DesktopAction) -> str:
    if action.tool not in STEP_LABELS:
        raise ValueError(f"unknown action tool {action.tool!r}")
    return STEP_LABELS[action.tool](action)


def describe_action(action: DesktopAction) -> str:
    if action.tool not in ACTION_TEXT:
        raise ValueError(f"unknown action tool {action.tool!r}")
    return ACTION_TEXT[action.tool](action)


def pointer_line(state: SessionState) -> str:
    if state.phase is Phase.READY:
        return POINTER_READY
    return f"unavailable, {state.shown()}"


def report_lines(observation: Observation) -> list[str]:
    lines = [f"result: {line}" for line in observation.results]
    return lines + [f"refused: {line}" for line in observation.refusals]


def pointer_problem(state: SessionState) -> PointerProblem | None:
    if state.phase is Phase.READY or state.detail is None:
        return None
    return PointerProblem(
        state.phase,
        f"Dexter is unavailable, so the agent clicks by pixel for now: {state.detail}",
    )


def refusal_line(refusal: Refusal) -> str:
    line = f"{refusal.kind} {refusal.id}: {REFUSAL_REASONS[refusal.reason]}"
    return f"{line}. Give it a new id to play it again" if refusal.kind == "set" else line


def point_size_limits(display: Rect) -> ImageLimits:
    tiles_w = math.ceil(display.w / IMAGE_TOKEN_SIDE)
    tiles_h = math.ceil(display.h / IMAGE_TOKEN_SIDE)
    return ImageLimits(
        shown_side=max(display.w, display.h),
        max_side=min(max(tiles_w, tiles_h) * IMAGE_TOKEN_SIDE, IMAGE_MAX_SIDE),
        max_tokens=min(tiles_w * tiles_h, IMAGE_MAX_TOKENS),
        token_side=IMAGE_TOKEN_SIDE,
    )


def area_of(look: Look, frame: Frame) -> Rect:
    frame.point(look.x, look.y)
    frame.point(look.x + look.w - 1, look.y + look.h - 1)
    scale_x = frame.rect.w / frame.width
    scale_y = frame.rect.h / frame.height
    left = round(look.x * scale_x)
    top = round(look.y * scale_y)
    right = round((look.x + look.w) * scale_x)
    bottom = round((look.y + look.h) * scale_y)
    return Rect(
        frame.rect.x + left,
        frame.rect.y + top,
        max(right - left, 1),
        max(bottom - top, 1),
    )


class Desktop:
    def __init__(
        self,
        adapter: Adapter,
        address: ServerAddress | None,
        pointer_timeout_s: float,
        idle_timeout_s: float,
        pointer_retries: int,
        idle_replays: int,
        wait_still_s: float,
        *,
        trace_dir: Path | None,
        host: DesktopHost | None = None,
        compact: bool = False,
    ) -> None:
        self.trace_dir = trace_dir
        self.host = host
        self.compact = compact
        self.points: dict[str, ScreenPoint] = {}
        self.wait_still_s = wait_still_s
        self.pointer_retries = pointer_retries
        self.idle_replays = idle_replays
        self.pointer_timeout_s = pointer_timeout_s
        self.idle_timeout_s = idle_timeout_s
        self.adapter = adapter
        self.address = address
        self.guard = threading.RLock()
        self.session: DexterSession | None = None
        self.closed = False
        self.batch: Batch | None = None
        self.batches: list[Batch] = []
        self.described: dict[str, str] = {}
        self.labels: dict[str, str] = {}
        self.unread_events: list[Event] = []
        self.reader = threading.Lock()
        self.gates: list[Gate] = []
        self.pauses: set[str] = set()
        self.looking: tuple[Rect, Rect] | None = None

    def open(self) -> None:
        with self.guard:
            if self.closed or self.session is not None:
                raise RuntimeError("a desktop opens once and cannot open after close")
        self.connect()

    def connect(self) -> None:
        session = open_session(
            self.adapter,
            self.address,
            prompt=None,
            takeover_s=TAKEOVER_S,
            link_loss=LinkLoss.KEEP_LOCAL,
            trace_dir=self.trace_dir,
        )
        with self.guard:
            self.session = session
            closed = self.closed
            for reason in self.pauses:
                session.pause(reason)
        if closed:
            session.close()
            raise RuntimeError("the desktop was closed while it opened")

    def follow_front_display(self) -> None:
        """A session sees one display. When the work moved to another one, opens a session there."""
        if self.host is None or not self.batch_finished():
            return
        session = self.require_open()
        if not session.live() or self.host.front_display() == session.displays()[0]:
            return
        logger.info("desktop moves to another display")
        events = list(session.report(0).events)
        session.close()
        with self.guard:
            self.unread_events += events
            self.batch = None
            self.looking = None
        self.connect()

    def close(self) -> None:
        logger.info("desktop close")
        with self.guard:
            self.closed = True
            session = self.session
        self.cancel_gates()
        if session is not None:
            session.close()

    def hold_keyboard(self) -> None:
        self.pause(TYPING_PAUSE)

    def release_keyboard(self) -> None:
        self.resume(TYPING_PAUSE)

    def hold_for_question(self) -> None:
        self.pause(QUESTION_PAUSE)

    def release_for_answer(self) -> None:
        self.resume(QUESTION_PAUSE)

    def pause(self, reason: str) -> None:
        with self.guard:
            self.pauses.add(reason)
            if self.session is not None and self.session.live():
                self.session.pause(reason)

    def resume(self, reason: str) -> None:
        with self.guard:
            self.pauses.discard(reason)
            if self.session is not None and self.session.live():
                self.session.resume(reason)

    def cancel_gates(self) -> None:
        with self.guard:
            gates = list(self.gates)
        for gate in gates:
            gate.cancel()

    def stop_batch(self) -> None:
        logger.info("desktop stop")
        session = self.require_open()
        self.cancel_gates()
        session.stop()

    def approve(self, request: ConfirmRequest, prepare: Callable[[], None]) -> None:
        gate = request.action.gate
        gate.require_waiting()
        prepare()
        if self.require_open().displays()[0] != request.display:
            raise ApprovalStale("the display changed after the question was shown")
        gate.decide(APPROVED)

    def reject(self, request: ConfirmRequest) -> None:
        request.action.gate.decide(REJECTED)
        self.stop_batch()

    def confirm_request(self, session: DexterSession, report: Report) -> ConfirmRequest | None:
        if report.active is None:
            return None
        action = report.active.step.action
        if not isinstance(action, ConfirmedAction) or not action.gate.waiting():
            return None
        return ConfirmRequest(
            step_id=report.active.step.id,
            question=action.question,
            effect=action.effect,
            display=session.displays()[0],
            action=action,
        )

    def view_of(self, display: Rect) -> Rect:
        with self.guard:
            looking = self.looking
        if looking is not None and looking[0] == display:
            return looking[1]
        if self.compact and self.host is not None:
            return self.host.front_view(display)
        return display

    def limits_of(self, display: Rect) -> ImageLimits:
        return COMPACT_IMAGE if self.compact else point_size_limits(display)

    def glance(self) -> bytes:
        session = self.require_open()
        display = session.displays()[0]
        return session.frame(self.view_of(display), limits=self.limits_of(display)).jpeg

    def look(self, look: Look | None, observation: Observation) -> None:
        session = self.require_open()
        display = session.displays()[0]
        with refusing_bad_actions():
            if display != observation.display:
                raise StaleFrame
            view = None if look is None else area_of(look, observation.frame)
        with self.guard:
            self.looking = None if view is None else (display, view)

    def batch_finished(self) -> bool:
        with self.guard:
            batch = self.batch
        return batch is None or batch.progress().status not in (
            BatchStatus.RUNNING,
            BatchStatus.HELD,
        )

    def observe(self, wait_s: float) -> Observation:
        if not wait_s >= 0:
            raise ValueError(f"the wait must be zero or more seconds, got {wait_s!r}")
        if not self.reader.acquire(blocking=False):
            raise RuntimeError("an observation is already reading the reports")
        try:
            return self.read_observation(wait_s)
        finally:
            self.reader.release()

    def read_observation(self, wait_s: float) -> Observation:
        self.follow_front_display()
        session = self.require_open()
        report = session.report(wait_s)
        with self.guard:
            events = self.unread_events + list(report.events)
            self.unread_events = []
        display = session.displays()[0]
        view = self.view_of(display)
        fetch_frame = cache(lambda: session.frame(view, limits=self.limits_of(display)))
        results = self.read_results(events, fetch_frame)
        try:
            return self.build_observation(session, report, events, results, display, fetch_frame)
        except BaseException:
            with self.guard:
                self.unread_events = events + self.unread_events
            raise

    def build_observation(
        self,
        session: DexterSession,
        report: Report,
        events: list[Event],
        results: list[str],
        display: Rect,
        fetch_frame: Callable[[], Frame],
    ) -> Observation:
        refusals = [refusal_line(e) for e in events if isinstance(e, Refusal)]
        held = None if report.held is None else report.held.id
        observation = Observation(
            fetch_frame=fetch_frame,
            display=display,
            running=report.held is None and (report.active is not None or bool(report.pending)),
            active=None if report.active is None else report.active.step.id,
            pending=tuple(step_id for step_id in report.pending if step_id != held),
            held=held,
            held_failures=0 if report.held is None else report.held.failures,
            results=tuple(results),
            refusals=tuple(refusals),
            playing_line=self.playing_line(report),
            queued_lines=tuple(self.text_of(i) for i in report.pending if i != held),
            pointer=pointer_line(report.state),
            pointer_problem=pointer_problem(report.state),
            confirming=self.confirm_request(session, report),
            steps=self.steps_of(report, held),
            windows=session.windows(),
            batch_size=0 if self.batch is None else len(self.batch.ids),
            fetch_elements=tuple if self.host is None else self.host.read_elements,
            grid=GRID if self.compact else None,
        )
        if observation.results or observation.refusals or not observation.running:
            observation.capture()
        return observation

    def steps_of(self, report: Report, held: str | None) -> tuple[BatchStep, ...]:
        with self.guard:
            playing = [] if report.active is None else [report.active.step.id]
            queued = [step_id for step_id in report.pending if step_id != held]
            return tuple(
                BatchStep(
                    step_id, self.labels[step_id], "playing" if step_id in playing else "queued"
                )
                for step_id in playing + queued
            )

    def board(self) -> tuple[BatchStep, ...]:
        with self.guard:
            batches = list(self.batches)
            labels = dict(self.labels)
        states: dict[str, StepState] = {}
        for batch in batches:
            progress = batch.progress()
            for result in progress.results:
                states[result.id] = ENDED_STATES[result.status]
            if progress.active is not None:
                states[progress.active.step.id] = "playing"
            for step in progress.pending:
                states[step.id] = "queued"
        return tuple(
            BatchStep(step_id, labels[step_id], state, self.points.get(step_id))
            for step_id, state in states.items()
        )

    def playing_line(self, report: Report) -> str:
        active = report.active
        if active is None:
            return "nothing"
        return f"{active.step.id} {self.text_of(active.step.id)} for {active.seconds:.1f} s"

    def read_results(self, events: list[Event], fetch_frame: Callable[[], Frame]) -> list[str]:
        lines: list[str] = []
        for index, event in enumerate(events):
            try:
                if isinstance(event, Ended):
                    raise event.error
                if isinstance(event, Refusal):
                    continue
                lines.append(self.event_line(event, fetch_frame))
            except BaseException:
                with self.guard:
                    self.unread_events = events[:index] + events[index + 1 :] + self.unread_events
                raise
        return lines

    def event_line(self, event: Event, fetch_frame: Callable[[], Frame]) -> str:
        if isinstance(event, StepEnded):
            return self.ended_line(event, fetch_frame)
        if type(event) not in EVENT_TEXT:
            raise TypeError(f"no text for the event {event!r}")
        return EVENT_TEXT[type(event)](event)

    def ended_line(self, event: StepEnded, fetch_frame: Callable[[], Frame]) -> str:
        result = event.result
        what = f"{result.id} {self.text_of(result.id)}"
        match result.status:
            case StepStatus.DONE if isinstance(result.value, PointerEnd):
                return f"{what}: {pointer_outcome(result.value, frame_place(fetch_frame()))}"
            case StepStatus.DONE:
                return f"{what}: done"
            case StepStatus.STOPPED:
                return f"{what}: stopped"
            case StepStatus.FAILED:
                held = ". The batch is held at this step" if event.held else ""
                return f"{what}: failed: {failure_text(result.error, fetch_frame)}{held}"
        raise ValueError(f"unknown step status {result.status!r}")

    def apply_check(
        self, reply: Edit, observation: Observation, *, keep_hold: bool = False
    ) -> Edit:
        with refusing_bad_actions():
            actions = self.convert(self.require_open(), reply.set_, observation)
            change = Change(tuple(actions), tuple(reply.remove))
            with self.guard:
                if self.batch is None:
                    raise ActionRefused("The batch ended. Verify the current screen.")
                return self.edit_batch(self.batch, change, reply, keep_hold=keep_hold)

    def apply(self, reply: Submit | Edit, observation: Observation) -> None:
        logger.info("desktop apply %s", reply.kind)
        match reply.kind:
            case "submit":
                self.submit_actions(reply.actions, observation)
            case "edit":
                self.apply_check(reply, observation)
            case _:
                raise TypeError(f"apply takes a submit or an edit, got {reply.kind!r}")

    def submit_actions(self, replies: list[DesktopAction], observation: Observation) -> None:
        session = self.require_open()
        with refusing_bad_actions():
            actions = self.convert(session, replies, observation)
            with self.guard:
                self.start_batch(session.submit(actions))
                self.describe(replies)

    def append_actions(self, replies: list[DesktopAction], observation: Observation) -> None:
        session = self.require_open()
        with refusing_bad_actions():
            actions = self.convert(session, replies, observation)
            with self.guard:
                batch = self.batch
                if batch is None:
                    raise ActionRefused("The batch ended. Verify the current screen.")
                try:
                    result = batch.edit(Change(tuple(actions), ()), keep_hold=True)
                except BatchHeld as error:
                    raise ActionRefused(HELD_DURING_REPLY.format(error.step_id)) from error
                except BatchEnded as error:
                    if batch.progress().status is not BatchStatus.COMPLETE:
                        raise ActionRefused(BATCH_ENDED_DURING_CHECK) from error
                    self.start_batch(session.submit(actions))
                    self.describe(replies)
                    return
                self.accept_edit(result, Edit(kind="edit", set=replies))

    def start_batch(self, batch: Batch) -> None:
        with self.guard:
            self.batch = batch
            self.batches.append(batch)

    def edit_batch(self, batch: Batch, change: Change, reply: Edit, *, keep_hold: bool) -> Edit:
        try:
            result = batch.edit(change, keep_hold=keep_hold)
        except BatchHeld as error:
            raise ActionRefused(HELD_DURING_REPLY.format(error.step_id)) from error
        except BatchEnded as error:
            raise ActionRefused(BATCH_ENDED_DURING_CHECK) from error
        return self.accept_edit(result, reply)

    def accept_edit(self, result: EditResult, reply: Edit) -> Edit:
        refused = {item.id for item in result.refused}
        accepted = [item for item in reply.set_ if item.id not in refused]
        removed = [key for key in reply.remove if key not in refused]
        if not accepted and not removed:
            raise ActionRefused(
                "The steps have already started or ended. Check the current screen."
            )
        self.describe(accepted)
        return reply.model_copy(update={"set_": accepted, "remove": removed})

    def text_of(self, step_id: str) -> str:
        with self.guard:
            return self.described[step_id]

    def describe(self, replies: list[DesktopAction]) -> None:
        for reply in replies:
            self.described[reply.id] = describe_action(reply)
            self.labels[reply.id] = step_label(reply)

    def convert(
        self, session: DexterSession, replies: list[DesktopAction], observation: Observation
    ) -> list[Action]:
        display = session.displays()[0]
        tools = [reply.action.tool if reply.tool == "confirm" else reply.tool for reply in replies]
        state = session.state()
        if "pointer" in tools and state.phase is not Phase.READY:
            raise ValueError(
                f"The pointer is {pointer_line(state)}. "
                "Use click, drag, move and scroll at pixels of the current frame."
            )
        if any(tool in COORDINATE_TOOLS for tool in tools) and display != observation.display:
            raise StaleFrame
        if observation.grid:
            replies = [from_grid(reply, observation.frame, observation.grid) for reply in replies]
        actions = [
            self.guard_risky(
                named_target(
                    convert_action(reply, observation.frame, display, self),
                    lambda: observation.elements,
                ),
                reply,
                observation,
            )
            for reply in replies
        ]
        with self.guard:
            self.points.update(
                {
                    reply.id: click.at
                    for reply, action in zip(replies, actions, strict=True)
                    if isinstance(click := plain_action(action), Click)
                }
            )
        with self.guard:
            self.gates += [a.gate for a in actions if isinstance(a, ConfirmedAction)]
        return actions

    def guard_risky(self, action: Action, reply: DesktopAction, observation: Observation) -> Action:
        """Asks the user before a step that may be hard to undo, whatever the model planned."""
        if self.host is None or reply.tool == "confirm":
            return action
        target = risky_target(action, observation.elements)
        if target is None:
            return action
        question = CONFIRM_STEP.format(target)
        return ConfirmedAction(question, describe_action(reply), action, Gate(), id=reply.id)

    def require_open(self) -> DexterSession:
        with self.guard:
            session = self.session
        if session is None:
            raise RuntimeError("the desktop is not open")
        return session


ACTION_MODELS = get_args(get_args(DesktopAction)[0])
COORDINATE_TOOLS = frozenset(
    tool_of(model)
    for model in ACTION_MODELS
    if "x" in model.model_fields or "area" in model.model_fields
)


class DesktopHost(Protocol):
    """What the operating system can tell about the window in front."""

    def read_elements(self) -> tuple[Element, ...]: ...

    def press(self, element: Element) -> bool: ...

    def front_view(self, display: Rect) -> Rect: ...

    def front_display(self) -> Rect: ...

    def switch_to(self, name: str) -> bool: ...

    def require_input_allowed(self) -> None: ...

    def borrowed_cursor(self) -> AbstractContextManager[None]: ...


@dataclass(frozen=True)
class NamedClick(Action):
    """Clicks a control UI Automation can name, and leaves every other target to Dexter."""

    label: str
    host: DesktopHost
    pointer: Pointer
    tool: ClassVar[str] = "pointer"

    def run(self, controls, stopped: threading.Event) -> object:
        element = find_element(self.host.read_elements(), self.label)
        if element is None or not inside(self.pointer.view, element):
            return self.pointer.run(controls, stopped)
        if self.host.press(element):
            return None
        return Click(ScreenPoint(element.x, element.y), "left", 1).run(controls, stopped)


@dataclass(frozen=True)
class HostInput(Action):
    """Fails a step Windows would drop silently, and gives the user the cursor back after it.

    Keys leave the cursor alone, so the user may keep moving it while the agent types. A click on
    `element` goes through UI Automation when the control takes it, which needs no cursor at all.
    """

    host: DesktopHost
    action: Action
    element: Element | None = None
    tool: ClassVar[str] = "input"

    def run(self, controls, stopped: threading.Event) -> object:
        self.host.require_input_allowed()
        if isinstance(self.action, Type | Key):
            return self.action.run(controls, stopped)
        if self.element is not None and self.host.press(self.element):
            return None
        with self.host.borrowed_cursor():
            return self.action.run(controls, stopped)


@dataclass(frozen=True)
class SwitchWindow(Action):
    """Brings an open window to the front. The next observation is of the display it is on."""

    title: str
    host: DesktopHost
    tool: ClassVar[str] = "switch"

    def run(self, controls, stopped: threading.Event) -> object:
        if not self.host.switch_to(self.title):
            raise ValueError(f"no single open window is called {self.title!r}")
        return None


def inside(view: Rect | int, element: Element) -> bool:
    if isinstance(view, int):
        return True
    return view.x <= element.x < view.x + view.w and view.y <= element.y < view.y + view.h


def pointer_of(reply, frame: Frame, display: Rect, desktop: Desktop) -> Action:
    pointer = Pointer(
        reply.instruction,
        pointer_view(reply, frame, display),
        desktop.pointer_timeout_s,
        EndRule.STATUS,
        idle_s=desktop.idle_timeout_s,
        timeout_retries=desktop.pointer_retries,
        idle_replays=desktop.idle_replays,
        id=reply.id,
    )
    named = PLAIN_CLICK.match(reply.instruction)
    if desktop.host is None or named is None:
        return pointer
    return NamedClick(named.group(1), desktop.host, pointer, id=reply.id)


def named_target(action: Action, elements: Callable[[], tuple[Element, ...]]) -> Action:
    """Ties a plain left click to the control whose place the model copied from the list."""
    if not isinstance(action, HostInput) or not isinstance(action.action, Click):
        return action
    click = action.action
    if click.button != "left" or click.count != 1:
        return action
    for element in elements():
        offset = max(abs(element.x - click.at.x), abs(element.y - click.at.y))
        if element.kind != TEXT and offset <= GRID_ERROR_POINTS:
            return replace(action, element=element)
    return action


def by_host(action: Action, desktop: Desktop) -> Action:
    return action if desktop.host is None else HostInput(desktop.host, action, id=action.id)


def plain_action(action: Action) -> Action:
    return action.action if isinstance(action, HostInput) else action


def risky_target(action: Action, elements: tuple[Element, ...]) -> str | None:
    action = plain_action(action)
    if isinstance(action, Key):
        keys = {key.lower() for key in action.keys}
        return "+".join(action.keys) if keys >= {"shift", "delete"} else None
    if isinstance(action, NamedClick | Pointer):
        text = action.label if isinstance(action, NamedClick) else action.instruction
        return text if risky(text) else None
    if not isinstance(action, Click):
        return None
    near = (
        e
        for e in elements
        if abs(e.x - action.at.x) <= SAME_TARGET_POINTS
        and abs(e.y - action.at.y) <= SAME_ROW_POINTS
    )
    return next((e.label for e in near if e.kind in PRESSED_KINDS and risky(e.label)), None)


def from_grid(reply: DesktopAction, frame: Frame, grid: int) -> Any:
    """Turns 0 to `grid` coordinates into pixels of the frame."""
    if reply.tool == "confirm":
        return reply.model_copy(update={"action": from_grid(reply.action, frame, grid)})
    sides = {"x": frame.width, "to_x": frame.width, "y": frame.height, "to_y": frame.height}
    pixels = {
        name: min(getattr(reply, name) * side // grid, side - 1)
        for name, side in sides.items()
        if hasattr(reply, name)
    }
    return reply.model_copy(update=pixels) if pixels else reply


def failure_text(error: BaseException | None, fetch_frame: Callable[[], Frame]) -> str:
    if isinstance(error, PointerFailed):
        return f"the pointer did not do its job: {pointer_outcome(error.end, frame_place(fetch_frame()))}"
    return str(error)


def pointer_view(reply, frame: Frame, display: Rect) -> Rect | int:
    if reply.area is not None:
        return area_of(reply.area, frame)
    if reply.window is not None:
        return reply.window
    return display


def wait_of(reply, desktop: Desktop) -> Wait:
    still_s = desktop.wait_still_s if reply.seconds >= desktop.wait_still_s else None
    return Wait(reply.seconds, still_s=still_s, id=reply.id)


def key_of(reply, desktop: Desktop) -> Key:
    desktop.require_open().require_keys(reply.keys)
    return Key(reply.keys, id=reply.id)


def switch_of(reply, desktop: Desktop) -> SwitchWindow:
    if desktop.host is None:
        raise ValueError("this computer cannot switch windows by title")
    return SwitchWindow(reply.title, desktop.host, id=reply.id)


ACTIONS = {
    "pointer": lambda r, f, d, desktop: by_host(pointer_of(r, f, d, desktop), desktop),
    "click": lambda r, f, d, desktop: by_host(
        Click(f.point(r.x, r.y), r.button, r.count, id=r.id), desktop
    ),
    "drag": lambda r, f, d, desktop: by_host(
        Drag(f.point(r.x, r.y), f.point(r.to_x, r.to_y), id=r.id), desktop
    ),
    "move": lambda r, f, d, desktop: Move(f.point(r.x, r.y), id=r.id),
    "scroll": lambda r, f, d, desktop: by_host(
        Scroll(f.point(r.x, r.y), r.notches, id=r.id), desktop
    ),
    "type": lambda r, f, d, desktop: by_host(Type(r.text, id=r.id), desktop),
    "press_key": lambda r, f, d, desktop: by_host(key_of(r, desktop), desktop),
    "wait": lambda r, f, d, desktop: wait_of(r, desktop),
    "switch": lambda r, f, d, desktop: switch_of(r, desktop),
    "confirm": lambda r, f, d, desktop: ConfirmedAction(
        r.question,
        describe_action(r.action),
        convert_action(r.action, f, d, desktop),
        Gate(),
        id=r.id,
    ),
}


def convert_action(reply: DesktopAction, frame: Frame, display: Rect, desktop: Desktop) -> Action:
    if reply.tool not in ACTIONS:
        raise ValueError(f"unknown action tool {reply.tool!r}")
    return ACTIONS[reply.tool](reply, frame, display, desktop)
