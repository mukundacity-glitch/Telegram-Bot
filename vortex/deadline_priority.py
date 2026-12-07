"""One protected, evidence-led Press -> Value sequence per official FPL gameweek."""
from datetime import timedelta
import os

from .autonomous_schedule import Slot, publication_key, retryable, season_id
from .matchday_press import STATE as PRESS_STATE, matchdays, report_target
from .press_schedule import conference_times
from .telegram_spacing import GAP, IN_FLIGHT
from .publishing_window import ZONE

VALUE_BOARD = Slot("task1", "value-board", 0)
LEAD = timedelta(minutes=90)
HEARTBEAT = timedelta(minutes=15)
RESERVE = GAP + IN_FLIGHT
# Leave room for the shared cooldown and one ordinary heartbeat before lead.
PRESS_FALLBACK_LEAD = LEAD + GAP + HEARTBEAT + IN_FLIGHT


def enabled():
    return os.getenv("FPL_PROTECT_GAMEWEEK_DEADLINE", "").lower() == "true"


def press_cutoff(day):
    return day["deadline"] - LEAD


def press_target(day, row):
    timetable = row.get("timetable") or {}
    times = conference_times(timetable, day["deadline"])
    # Keep the actual conference-aware target; with incomplete timings, start
    # looking for existing verified reports early enough for the paired board.
    return report_target(day["deadline"], times, len(day["pairs"]),
                         fallback=PRESS_FALLBACK_LEAD)


def focus(snapshot, now, press_state, editorial):
    """Return the next protected job, preserving the original receipt keys."""
    gw = snapshot.gameweek()
    for day in matchdays(snapshot, now):
        if day["gw"] != gw:
            continue
        cutoff = press_cutoff(day)
        if now >= cutoff:
            continue
        row = press_state.get(day["key"], {})
        target = press_target(day, row)
        press_sent = bool(row.get("message") and row.get("discord_message"))
        key = publication_key(VALUE_BOARD, now, gw, season_id(snapshot, now))
        prior = editorial.get(key, {})
        if press_sent:
            if not retryable(prior):
                return None
            return VALUE_BOARD.edition, now, cutoff
        # Reserve before a known time, and release regular posts when a
        # real later presser makes the 90-minute pair physically impossible.
        if target >= cutoff:
            return None
        if now >= target - RESERVE:
            return "press-roundup", min(max(target, now + HEARTBEAT), cutoff), cutoff
    return None


def next_reservation(snapshot, now, press_state):
    """Fence a routine render that could finish inside a protected window."""
    gw = snapshot.gameweek()
    for day in matchdays(snapshot, now):
        if day["gw"] != gw:
            continue
        row = press_state.get(day["key"], {})
        if row.get("message") and row.get("discord_message"):
            return None
        target = press_target(day, row)
        edge = target - RESERVE
        if now < edge < target < press_cutoff(day):
            return edge
    return None


def report(now, focus, *, status="deadline-reserved", delivered=False, reason=None):
    name, target, cutoff = focus
    result = {
        "status": status, "at": now.isoformat(), "eastern_at": now.astimezone(ZONE).isoformat(),
        "queue_enumerated": False, "posts_processed": 0, "new_posts": int(delivered),
        "posts_failed": 0, "posts_retry_pending": 0,
        "next_due": {"post": name, "trigger": target.isoformat()},
        "deadline_protection": {"edition": name, "cutoff": cutoff.isoformat()},
    }
    if reason:
        result["deadline_protection"]["reason"] = reason
    return result
