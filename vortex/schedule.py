"""Eastern-time publication windows, resolved from GitHub's triggering cron."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .notebook_slots import BY_KEY as NOTEBOOK_SLOTS

TIMEZONE = ZoneInfo("America/New_York")
POSITION_WATCH = "form-minutes-targets"
RETIRED_POSITION_WATCHES = frozenset({"defender-watch", "goalkeeper-striker-watch"})
SUNDAY_BOARDS = ("elite", "daily_stats", POSITION_WATCH)
WEEKLY_DUAL_BOARDS = (*SUNDAY_BOARDS, *NOTEBOOK_SLOTS)
SLOT_CRONS: dict[str, str] = {
    "0 6 * * 0": "elite",
    "0 8 * * 0": "daily_stats",
    "0 10 * * 0": POSITION_WATCH,
    "30 17 * * *": "review",
    "30 18 * * *": "sell",
    # Backup schedule checks 15 minutes later; previously delivered slots are skipped.
    "15 6 * * 0": "elite",
    "15 8 * * 0": "daily_stats",
    "15 10 * * 0": POSITION_WATCH,
    "45 17 * * *": "review",
    "45 18 * * *": "sell",
    **{f"{minute} {slot.hour} * * {(slot.weekday + 1) % 7}": slot.key
       for slot in NOTEBOOK_SLOTS.values() for minute in (0, 15)},
}
SLOT_HOURS: dict[str, tuple[int, int]] = {
    "elite": (6, 0),
    "daily_stats": (8, 0),
    POSITION_WATCH: (10, 0),
    "review": (17, 30),
    "sell": (18, 30),
    **{slot.key: (slot.hour, 0) for slot in NOTEBOOK_SLOTS.values()},
}


def legacy_slots(now: datetime) -> dict[str, tuple[int, int]]:
    """The first three editions are Sunday-only; keep their permanent identities."""
    sunday = now.astimezone(TIMEZONE).weekday() == 6
    return {name: clock for name, clock in SLOT_HOURS.items()
            if (name not in SUNDAY_BOARDS or sunday)
            and (name not in NOTEBOOK_SLOTS or NOTEBOOK_SLOTS[name].weekday == now.astimezone(TIMEZONE).weekday())}


def _check_weekly_window(slot: str, current: datetime) -> str:
    eastern = current.astimezone(TIMEZONE)
    if slot in NOTEBOOK_SLOTS and not NOTEBOOK_SLOTS[slot].due(eastern):
        raise ValueError("Notebook edition is not due at this Eastern date and time")
    if slot in SUNDAY_BOARDS and (slot not in legacy_slots(eastern) or
                                 (eastern.hour, eastern.minute) < SLOT_HOURS[slot]):
        hour, minute = SLOT_HOURS[slot]
        number = SUNDAY_BOARDS.index(slot) + 1
        raise ValueError(f"The #{number} slot is eligible on Sunday from {hour:02d}:{minute:02d} Eastern only")
    return slot


def resolve_slot(requested: str, scheduled_cron: str | None, current: datetime) -> str:
    if requested != "auto":
        if requested == POSITION_WATCH or requested in NOTEBOOK_SLOTS:
            raise ValueError("Position Watch is available through the Sunday due queue only"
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
