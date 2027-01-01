from datetime import datetime

import pytest
from pydantic import ValidationError

from app.main import CameraSettings
from app.schedule import capture_window


@pytest.mark.parametrize(
    "start,end,clock,expected",
    [
        ("08:00", "18:00", "07:59", False),
        ("08:00", "18:00", "08:00", True),
        ("08:00", "18:00", "17:59", True),
        ("08:00", "18:00", "18:00", False),
        ("18:00", "06:00", "18:00", True),
        ("18:00", "06:00", "23:59", True),
        ("18:00", "06:00", "00:00", True),
        ("18:00", "06:00", "05:59", True),
        ("18:00", "06:00", "06:00", False),
        ("18:00", "06:00", "12:00", False),
        ("00:00", "00:00", "12:00", True),
        ("06:00", "06:00", "01:00", True),
    ],
)
def test_capture_window(start, end, clock, expected):
    assert capture_window(start, end, datetime.fromisoformat("2026-10-10T" + clock)) is expected


def test_invalid_schedule_and_default():
    body = {"delivery": False, "timelapse": True, "roi": [0.1, 0.1, 0.5, 0.5], "interval": 180}
    assert CameraSettings(**body).timelapse_start == "00:00"
    for clock in ("24:00", "8:00", "12:60", "", "12:00:01"):
        with pytest.raises(ValidationError):
            CameraSettings(**body, timelapse_end=clock)
