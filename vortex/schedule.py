"""Eastern-time publication windows, resolved from GitHub's triggering cron."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .chip_pitch_slots import CHIP_SLOTS
from .notebook_slots import BY_KEY as NOTEBOOK_SLOTS
from .mini_league_model import KEY as MINI_LEAGUE
from .wednesday_slots import WEDNESDAY_SLOTS, WEDNESDAY_EXISTING, active as refreshed_wed
from .thursday_slots import THURSDAY_SLOTS, active as refreshed_thu

from .friday_slots import FRIDAY_SLOTS, active as refreshed_fri, eligible as friday_eligible

from .sunday_slots import SUNDAY_SLOTS, active as refreshed_sun

REFRESHED_WEEKLY = {**WEDNESDAY_SLOTS, **THURSDAY_SLOTS, **FRIDAY_SLOTS, **SUNDAY_SLOTS}

TIMEZONE = ZoneInfo("America/New_York")
POSITION_WATCH = "form-minutes-targets"
RETIRED_POSITION_WATCHES = frozenset({"defender-watch", "goalkeeper-striker-watch"})
# Python weekdays in America/New_York. Keep the established receipt keys.
PRIMARY_BOARDS = {MINI_LEAGUE: (0, 7, 0), "elite": (0, 15, 0), "daily_stats": (0, 19, 30), POSITION_WATCH: (1, 7, 0)}
WEEKLY_TIMES = {
    **PRIMARY_BOARDS,
    **{key: (day,hour,minute) for key, (_,_,day,hour,minute) in CHIP_SLOTS.items()},
    **REFRESHED_WEEKLY,
    **{slot.key: (slot.weekday, slot.hour, slot.minute) for slot in NOTEBOOK_SLOTS.values()},
}
WEEKLY_DUAL_BOARDS = tuple(WEEKLY_TIMES)
SLOT_CRONS: dict[str, str] = {
    "30 17 * * *": "review",
    "30 18 * * *": "sell",
    "45 17 * * *": "review",
    "45 18 * * *": "sell",
    **{f"{total % 60} {(total // 60) % 24} * * {(weekday + 1 + total // 1440) % 7}": key
       for key, (weekday, hour, minute) in WEEKLY_TIMES.items()
       for total in (hour*60+minute, hour*60+minute+15)},
}
SLOT_HOURS: dict[str, tuple[int, int]] = {
    **{key: (hour, minute) for key, (_, hour, minute) in WEEKLY_TIMES.items()},
    "review": (17, 30),
    "sell": (18, 30),
}


def legacy_slots(now: datetime) -> dict[str, tuple[int, int]]:
    """Return only editions eligible on this Eastern date."""
    weekday = now.astimezone(TIMEZONE).weekday()
    if refreshed_wed(now):
        return {name: clock for name, clock in SLOT_HOURS.items()
                if name in WEDNESDAY_SLOTS or name in WEDNESDAY_EXISTING}
    if refreshed_thu(now):
        return {name: SLOT_HOURS[name] for name in THURSDAY_SLOTS}
    if refreshed_fri(now):
        return {name: SLOT_HOURS[name] for name in FRIDAY_SLOTS if friday_eligible(name,now)}
    ordinary = {name: clock for name, clock in SLOT_HOURS.items()
                if name not in REFRESHED_WEEKLY and (name not in WEEKLY_TIMES or WEEKLY_TIMES[name][0] == weekday)}
    if refreshed_sun(now):
        ordinary.update({name: SLOT_HOURS[name] for name in SUNDAY_SLOTS})
    return ordinary


def weekly_board_due(slot: str, now: datetime) -> bool:
    from .fixture_dispatch import active_for
    if active_for(slot,now):
        return True
    weekday, hour, minute = WEEKLY_TIMES[slot]
    local = now.astimezone(TIMEZONE)
    return local.weekday() == weekday and (local.hour, local.minute) >= (hour, minute)


def _check_weekly_window(slot: str, current: datetime) -> str:
    from .fixture_dispatch import active_for
    if slot in WEEKLY_DUAL_BOARDS and active_for(slot,current):
        return slot
    if ((slot in WEDNESDAY_SLOTS and not refreshed_wed(current)) or
            (slot in THURSDAY_SLOTS and not refreshed_thu(current)) or
            (slot in FRIDAY_SLOTS and not friday_eligible(slot,current)) or
            (slot in SUNDAY_SLOTS and not refreshed_sun(current))):
        raise ValueError("This new board is not active outside its refreshed weekday queue")
    if slot in WEEKLY_TIMES and not weekly_board_due(slot, current):
        weekday, hour, minute = WEEKLY_TIMES[slot]
        from calendar import day_name
        raise ValueError(f"{slot} is eligible on {day_name[weekday]} from {hour:02d}:{minute:02d} Eastern only")
    return slot


def resolve_slot(requested: str, scheduled_cron: str | None, current: datetime) -> str:
    if requested != "auto":
        if requested in (POSITION_WATCH, MINI_LEAGUE) or requested in NOTEBOOK_SLOTS or requested in CHIP_SLOTS or requested in REFRESHED_WEEKLY:
            raise ValueError("Position Watch is available through the scheduled due queue only"
                             if requested == POSITION_WATCH else "Notebook boards use the due queue only")
        permitted = set(SLOT_HOURS) | {"preview-midfielders", "preview-team_analysis", "preview-prices", "buy", "preview-buy", "comparison", "preview-comparison", "start_bench", "preview-start_bench", "test", "discover", "preview", "projections", "preview-projections"} | {f"preview-{slot}" for slot in SLOT_HOURS}
        if requested not in permitted:
            raise ValueError(f"Unknown requested slot: {requested}")
        return _check_weekly_window(requested, current)
    if scheduled_cron:
        try:
            slot = SLOT_CRONS[scheduled_cron.strip()]
        except KeyError as error:
            raise ValueError("Unrecognized workflow schedule; refusing ambiguous delivery") from error
        return _check_weekly_window(slot, current)
    eastern = current.astimezone(TIMEZONE)
    for slot, hour_minute in legacy_slots(eastern).items():
        if (eastern.hour, eastern.minute) == hour_minute:
            return slot
    raise ValueError("Manual auto run is outside a configured posting time; choose a slot")


def captaincy_due(events: list[dict], current: datetime) -> bool:
    """Publish on the day before the next real FPL deadline, using Eastern dates."""
    tomorrow = current.astimezone(TIMEZONE).date() + timedelta(days=1)
    for event in events:
        if not isinstance(event, dict) or event.get("finished"):
            continue
        deadline = event.get("deadline_time")
        if not isinstance(deadline, str):
            continue
        try:
            parsed = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
        except ValueError:
            continue
        if parsed.astimezone(TIMEZONE).date() == tomorrow and parsed > current:
            return True
    return False
