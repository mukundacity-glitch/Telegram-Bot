"""One protected, evidence-led Press -> Value sequence per official FPL gameweek."""
from datetime import timedelta
import os

from .autonomous_schedule import Slot, publication_key, retryable, season_id
from .matchday_press import STATE as PRESS_STATE, matchdays, report_target
from .press_schedule import conference_times
from .telegram_spacing import GAP, IN_FLIGHT
from .publishing_window import ZONE, allowed

VALUE_BOARD = Slot("task1", "value-board", 0)
LEAD = timedelta(minutes=105)
PRESS_STOP = timedelta(minutes=150)
HEARTBEAT = timedelta(minutes=15)
RESERVE = GAP + IN_FLIGHT
# Leave room for the shared cooldown and one ordinary heartbeat before lead.
PRESS_FALLBACK_LEAD = timedelta(minutes=195)


def enabled():
    return os.getenv("FPL_PROTECT_GAMEWEEK_DEADLINE", "").lower() == "true"


def value_cutoff(day):
    return day["deadline"] - LEAD


def press_cutoff(day):
    return day["deadline"] - PRESS_STOP


def press_target(day, row):
    timetable = row.get("timetable") or {}
    times = conference_times(timetable, day["deadline"])
    # Keep the actual conference-aware target; with incomplete timings, start
    # looking for existing verified reports early enough for the paired board.
    return min(report_target(day["deadline"], times, len(day["pairs"]),
                             fallback=PRESS_FALLBACK_LEAD),
               day["deadline"] - PRESS_FALLBACK_LEAD)


def focus(snapshot, now, press_state, editorial):
    """Return the next protected job, preserving the original receipt keys."""
    gw = snapshot.gameweek()
    for day in matchdays(snapshot, now):
        if day["gw"] != gw:
            continue
        cutoff = value_cutoff(day)
        press_stop = press_cutoff(day)
        if now >= cutoff:
            continue
        row = press_state.get(day["key"], {})
        target = press_target(day, row)
        press_sent = bool(row.get("message") and row.get("discord_message"))
        key = publication_key(VALUE_BOARD, now, gw, season_id(snapshot, now))
        prior = editorial.get(key, {})
        if press_sent or now >= press_stop:
            if not retryable(prior):
                return None
            return VALUE_BOARD.edition, now, cutoff
        if now >= target - RESERVE:
            return "press-roundup", min(max(target, now + HEARTBEAT), press_stop), press_stop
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


def reserve_regular_window(now, outcome, read, write, path):
    """Journal actual reservations, not a projected weekday or a missed run."""
    from datetime import datetime
    row = outcome.get("deadline_protection")
    trigger = (outcome.get("next_due") or {}).get("trigger")
    if not row or not trigger or not allowed(now):
        return
    until = min(max(datetime.fromisoformat(trigger), now + HEARTBEAT), now + timedelta(hours=2))
    if until <= now:
        return
    date = now.astimezone(ZONE).date().isoformat()
    keep_from = (now.astimezone(ZONE).date()-timedelta(days=3)).isoformat()
    state = {key:value for key,value in read(path).items() if key >= keep_from}
    windows = state.setdefault(date, [])
    # Contiguous same-day heartbeats extend one actual reservation; distinct
    # windows must not be merged over an open regular slot.
    if windows and datetime.fromisoformat(windows[-1]["end"]) >= now:
        windows[-1]["end"] = max(datetime.fromisoformat(windows[-1]["end"]), until).isoformat()
    else:
        windows.append({"start": now.isoformat(), "end": until.isoformat()})
    write(path, state)
