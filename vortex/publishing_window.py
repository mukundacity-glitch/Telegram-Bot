"""One clock boundary for scheduled and manual production delivery.

The window is always resolved in America/New_York through ``zoneinfo`` so that
EST/EDT transitions are handled by the tz database rather than by a fixed UTC
offset. A publishing day starts at 05:00 and ends at 04:00 the next morning.
"""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import os
from contextvars import ContextVar
from contextlib import contextmanager

_before = ContextVar("editorial_cutoff", default=None)


@contextmanager
def before_cutoff(cutoff):
    # A nested renderer may impose a stricter cutoff, never extend the
    # dispatcher's already-active editorial deadline.
    previous = _before.get()
    effective = min(previous, cutoff) if previous is not None and cutoff is not None else (
        previous if cutoff is None else cutoff)
    token = _before.set(effective)
    try:
        yield
    finally:
        _before.reset(token)


def active_cutoff():
    return _before.get()


_press = ContextVar("matchday_press_delivery", default=False)

@contextmanager
def press_delivery():
    token = _press.set(True)
    try:
        yield
    finally:
        _press.reset(token)

def is_press_delivery():
    return _press.get()


ZONE = ZoneInfo('America/New_York')
OPEN_MINUTE = 5 * 60      # 05:00 ET inclusive
CLOSE_MINUTE = 4 * 60     # 04:00 ET exclusive
WINDOW_LABEL = '05:00–04:00 next day America/New_York'


def allowed(now=None):
    local = (now or datetime.now(timezone.utc)).astimezone(ZONE)
    minute = local.hour * 60 + local.minute
    return minute >= OPEN_MINUTE or minute < CLOSE_MINUTE


def publishing_date(now):
    """The publishing day started yesterday if it is before 05:00 ET."""
    local = now.astimezone(ZONE)
    return local.date() - timedelta(days=local.hour * 60 + local.minute < OPEN_MINUTE)


def window_end(now):
    day = publishing_date(now) + timedelta(days=1)
    return datetime(day.year, day.month, day.day, 4, tzinfo=ZONE)


class QuietHour(RuntimeError):
    # Known unsent: do not strand a pre-send receipt in an uncertain state.
    confirmed_rejection = True


def assert_allowed(now=None):
    cutoff = active_cutoff()
    if cutoff is not None and (now or datetime.now(timezone.utc)) >= cutoff:
        raise QuietHour('Editorial deadline protection: no late publication')
    if os.getenv('FPL_PUBLISH_WINDOW_ENFORCED', 'false').lower() == 'true' and not allowed(now):
        raise QuietHour(f'Outside {WINDOW_LABEL}; retain pending edition for next window')
