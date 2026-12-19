from datetime import datetime

import pytest

from open_skydive.assistant.agent import YEAR, soonest

NOW = datetime(2026, 12, 20, 0, 30).astimezone()


@pytest.mark.parametrize(
    ("written", "meant"),
    [
        (datetime(2027, 12, 21, 10), datetime(2026, 12, 21, 10)),
        (datetime(2026, 12, 21, 10), datetime(2026, 12, 21, 10)),
        (datetime(2026, 1, 3, 9), datetime(2027, 1, 3, 9)),
        (datetime(2026, 12, 20, 0, 10), datetime(2026, 12, 20, 0, 10)),
    ],
)
def test_a_reminder_goes_to_the_nearest_such_day(written, meant):
    assert soonest(written.astimezone(), NOW) == meant.astimezone()


def test_a_year_the_user_named_is_kept():
    assert YEAR.search("напомни через год")
    assert YEAR.search("remind me in May 2028")
    assert not YEAR.search("напомни завтра в десять")
