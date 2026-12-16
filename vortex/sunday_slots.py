"""Refreshed Sunday boards. Existing schedule and transport are shared."""
import os
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
SUNDAY_SLOTS = {
    "sun-defcon-attack": (6, 8, 0),
    "sun-suspension-watch": (6, 11, 0),
    "sun-rank-climb": (6, 13, 0),
}
SUNDAY_MODULES = {
    "sun-defcon-attack": "sun_defcon_attack",
    "sun-suspension-watch": "sun_suspension_watch",
    "sun-rank-climb": "sun_rank_climb",
}


def active(now):
    return (os.getenv("FPL_SUNDAY_REFRESHED", "").lower() == "true"
            and now.astimezone(ET).weekday() == 6)
