"""Eastern-time publication windows, resolved from GitHub's triggering cron."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .notebook_slots import BY_KEY as NOTEBOOK_SLOTS
from .chip_pitch_slots import CHIP_SLOTS

TIMEZONE = ZoneInfo("America/New_York")
POSITION_WATCH = "form-minutes-targets"
RETIRED_POSITION_WATCHES = frozenset({"defender-watch", "goalkeeper-striker-watch"})
# Python weekdays in America/New_York. Keep the established receipt keys.
PRIMARY_BOARDS = {"elite": (0, 15), "daily_stats": (0, 19), POSITION_WATCH: (1, 7)}
WEEKLY_TIMES = {
    **PRIMARY_BOARDS,
    **{key: (day, hour) for key, (_, _, day, hour) in CHIP_SLOTS.items()},
    **{slot.key: (slot.weekday, slot.hour) for slot in NOTEBOOK_SLOTS.values()},
}
WEEKLY_DUAL_BOARDS = tuple(WEEKLY_TIMES)
SLOT_CRONS: dict[str, str] = {
    "30 17 * * *": "review",
    "30 18 * * *": "sell",
    "45 17 * * *": "review",
    "45 18 * * *": "sell",
    **{f"{minute} {hour} * * {(weekday + 1) % 7}": key
       for key, (weekday, hour) in WEEKLY_TIMES.items() for minute in (0, 15)},
}
SLOT_HOURS: dict[str, tuple[int, int]] = {
    **{key: (hour, 0) for key, (_, hour) in WEEKLY_TIMES.items()},
    "review": (17, 30),
    "sell": (18, 30),
}


def legacy_slots(now: datetime) -> dict[str, tuple[int, int]]:
    """Return only editions eligible on this Eastern date."""
    weekday = now.astimezone(TIMEZONE).weekday()
    return {name: clock for name, clock in SLOT_HOURS.items()
            if name not in WEEKLY_TIMES or WEEKLY_TIMES[name][0] == weekday}


def weekly_board_due(slot: str, now: datetime) -> bool:
    weekday, hour = WEEKLY_TIMES[slot]
    local = now.astimezone(TIMEZONE)
    return local.weekday() == weekday and local.hour >= hour


def _check_weekly_window(slot: str, current: datetime) -> str:
    if slot in WEEKLY_TIMES and not weekly_board_due(slot, current):
        weekday, hour = WEEKLY_TIMES[slot]
        from calendar import day_name
        raise ValueError(f"{slot} is eligible on {day_name[weekday]} from {hour:02d}:00 Eastern only")
    return slot


def resolve_slot(requested: str, scheduled_cron: str | None, current: datetime) -> str:
    if requested != "auto":
        if requested == POSITION_WATCH or requested in NOTEBOOK_SLOTS or requested in CHIP_SLOTS:
            raise ValueError("Position Watch is available through the scheduled due queue only"
                             if requested == POSITION_WATCH else "Weekly boards use the due queue only")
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
