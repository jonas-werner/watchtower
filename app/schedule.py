"""Daily capture windows in the worker's local timezone, with an exclusive end."""

from datetime import datetime


def capture_window(start="00:00", end="00:00", now=None):
    if start == end:
        return True
    current = (now or datetime.now()).strftime("%H:%M")
    return start <= current < end if start < end else current >= start or current < end
