"""Named controls of the window in front, and how spoken words pick one of them."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

WORD = re.compile(r"\w+")
CLOSE_ENOUGH = 0.8
TEXT = "text"
"""A caption. It helps to find a place on the screen, but it is no control to press."""
RISKY = re.compile(
    r"\b(отправ|удал|стер|очист|оплат|купи|заказ|опублик|подтверд|формат|перезагр|выключ|сброс"
    r"|send|delete|remove|erase|pay|buy|purchase|order|publish|post|submit|confirm|format"
    r"|discard|reset|shut ?down|uninstall)"
)


@dataclass(frozen=True)
class Element:
    """`x` and `y` are the centre in screen points."""

    kind: str
    label: str
    x: int
    y: int


def plain(text: str) -> str:
    return " ".join(WORD.findall(text.lower().replace("ё", "е")))


def find_element(elements: Sequence[Element], spoken: str) -> Element | None:
    """Returns the one element the words name, or None when none or several fit equally well."""
    wanted = plain(spoken)
    if not wanted:
        return None
    named = [(plain(element.label), element) for element in elements if element.kind != TEXT]
    for group in (
        [e for label, e in named if label == wanted],
        [e for label, e in named if label.startswith(f"{wanted} ")],
        [e for label, e in named if SequenceMatcher(None, label, wanted).ratio() >= CLOSE_ENOUGH],
    ):
        places = {(element.x, element.y) for element in group}
        if places:
            return group[0] if len(places) == 1 else None
    return None


def risky(label: str) -> bool:
    """Says whether the control may do something the user cannot take back."""
    return RISKY.search(plain(label)) is not None
