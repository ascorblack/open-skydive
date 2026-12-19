"""Reads the named controls of the window in front through UI Automation."""

import logging
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any

import comtypes
import comtypes.client

from open_skydive.adapters import win32
from open_skydive.elements import TEXT, Element

comtypes.client.GetModule("UIAutomationCore.dll")
from comtypes.gen import UIAutomationClient as Uia  # noqa: E402

logger = logging.getLogger(__name__)

KINDS = {
    Uia.UIA_ButtonControlTypeId: "button",
    Uia.UIA_SplitButtonControlTypeId: "button",
    Uia.UIA_CheckBoxControlTypeId: "checkbox",
    Uia.UIA_RadioButtonControlTypeId: "radio",
    Uia.UIA_ComboBoxControlTypeId: "combo",
    Uia.UIA_EditControlTypeId: "edit",
    Uia.UIA_DocumentControlTypeId: "document",
    Uia.UIA_HyperlinkControlTypeId: "link",
    Uia.UIA_ListItemControlTypeId: "item",
    Uia.UIA_TreeItemControlTypeId: "item",
    Uia.UIA_MenuItemControlTypeId: "menu",
    Uia.UIA_TabItemControlTypeId: "tab",
    Uia.UIA_SliderControlTypeId: "slider",
    Uia.UIA_TextControlTypeId: TEXT,
}
PROPERTIES = (
    Uia.UIA_NamePropertyId,
    Uia.UIA_ControlTypePropertyId,
    Uia.UIA_BoundingRectanglePropertyId,
    Uia.UIA_IsEnabledPropertyId,
)
INVOKE = (Uia.UIA_InvokePatternId, Uia.IUIAutomationInvokePattern, "Invoke")
TOGGLE = (Uia.UIA_TogglePatternId, Uia.IUIAutomationTogglePattern, "Toggle")
SELECT = (Uia.UIA_SelectionItemPatternId, Uia.IUIAutomationSelectionItemPattern, "Select")
PRESSES = {
    "button": (INVOKE, TOGGLE),
    "link": (INVOKE,),
    "menu": (INVOKE,),
    "checkbox": (TOGGLE,),
    "radio": (SELECT,),
    "tab": (SELECT,),
}
"""What a click means for each kind. The others get a real click."""
UIA_TIMEOUT = -2146233083
CALL_TIMEOUT_MS = 1000
MAX_LABEL_CHARS = 60


class WindowElements:
    """UI Automation runs on one worker, so a hung application delays one read and nothing else."""

    def __init__(self) -> None:
        self.worker = ThreadPoolExecutor(1, "ui-automation")
        self.busy: Future | None = None
        self.lock = threading.Lock()
        self.client: Any = None
        self.request: Any = None
        self.condition: Any = None

    def read(self, timeout_s: float) -> tuple[Element, ...]:
        with self.lock:
            if self.busy is not None and not self.busy.done():
                return ()
            self.busy = reading = self.worker.submit(self.scan)
        try:
            return reading.result(timeout_s)
        except FutureTimeout:
            logger.warning("UI Automation did not answer within %.2f s", timeout_s)
        except (comtypes.COMError, OSError) as error:
            logger.warning("UI Automation failed: %s", error)
        return ()

    def prepare(self) -> None:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        self.client = comtypes.client.CreateObject(Uia.CUIAutomation8, interface=Uia.IUIAutomation2)
        self.client.ConnectionTimeout = CALL_TIMEOUT_MS
        self.client.TransactionTimeout = CALL_TIMEOUT_MS
        # Otherwise each press first tries to take the focus, for up to two seconds.
        self.client.AutoSetFocus = False
        self.request = self.client.CreateCacheRequest()
        for name in PROPERTIES:
            self.request.AddProperty(name)
        self.request.AutomationElementMode = Uia.AutomationElementMode_None
        kinds = [
            self.client.CreatePropertyCondition(Uia.UIA_ControlTypePropertyId, kind)
            for kind in KINDS
        ]
        shown = self.client.CreatePropertyCondition(Uia.UIA_IsOffscreenPropertyId, False)
        self.condition = self.client.CreateAndCondition(
            shown, self.client.CreateOrConditionFromArray(kinds)
        )

    @staticmethod
    def front() -> int:
        """The window in front, or 0 when that is one of ours."""
        handle = win32.user32.GetForegroundWindow()
        return handle if handle and win32.owner_pid(handle) != win32.own_pid() else 0

    def scan(self) -> tuple[Element, ...]:
        if self.client is None:
            self.prepare()
        handle = self.front()
        if not handle:
            return ()
        window = self.client.ElementFromHandle(handle)
        found = window.FindAllBuildCache(Uia.TreeScope_Descendants, self.condition, self.request)
        elements = (self.element(found.GetElement(index)) for index in range(found.Length))
        return tuple(element for element in elements if element is not None)

    def element(self, item: Any) -> Element | None:
        label = " ".join((item.CachedName or "").split())[:MAX_LABEL_CHARS]
        rect = item.CachedBoundingRectangle
        if not label or not item.CachedIsEnabled:
            return None
        if rect.right <= rect.left or rect.bottom <= rect.top:
            return None
        x, y = win32.to_points((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
        return Element(KINDS[item.CachedControlType], label, x, y)

    def press(self, element: Element, timeout_s: float) -> bool:
        """Presses a control the way a screen reader does. False means nothing was done."""
        with self.lock:
            if self.busy is not None and not self.busy.done():
                return False
            self.busy = pressing = self.worker.submit(self.press_now, element)
        try:
            return pressing.result(timeout_s)
        except FutureTimeout:
            if pressing.cancel():
                return False
            logger.warning("%r has not answered the press yet", element.label)
            return True
        except (comtypes.COMError, OSError) as error:
            logger.info("UI Automation cannot press %r: %s", element.label, error)
            return False

    def press_now(self, element: Element) -> bool:
        item = self.find(element)
        if item is None:
            return False
        if element.kind == "edit":
            item.SetFocus()
            return bool(item.CurrentHasKeyboardFocus)
        for pattern_id, interface, method in PRESSES.get(element.kind, ()):
            pattern = item.GetCurrentPattern(pattern_id)
            if not pattern:
                continue
            press = getattr(pattern.QueryInterface(interface), method)
            try:
                press()
            except comtypes.COMError as error:
                if error.hresult != UIA_TIMEOUT:
                    raise
                logger.info("%r is still busy with the press", element.label)
            return True
        return False

    def find(self, element: Element) -> Any:
        """The live control behind a cached one, when it is still where it was."""
        if self.client is None:
            self.prepare()
        handle = self.front()
        if not handle:
            return None
        window = self.client.ElementFromHandle(handle)
        named = self.client.CreatePropertyCondition(Uia.UIA_IsEnabledPropertyId, True)
        wanted = self.client.CreateAndCondition(self.condition, named)
        live = self.request.Clone()
        live.AutomationElementMode = Uia.AutomationElementMode_Full
        found = window.FindAllBuildCache(Uia.TreeScope_Descendants, wanted, live)
        items = (found.GetElement(index) for index in range(found.Length))
        return next((item for item in items if self.element(item) == element), None)

    def close(self) -> None:
        self.worker.shutdown(wait=False, cancel_futures=True)
