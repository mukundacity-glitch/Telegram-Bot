"""Only the three requested Wednesday additions and their clean calendar."""
import os
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
WEDNESDAY_SLOTS = {
    "wed-fixture-guide": (2, 11, 0),
    "wed-most-sold": (2, 17, 0),
    "wed-team-desk": (2, 21, 0),
}
MODULES = {
    "wed-fixture-guide": "wed_fixture_guide",
    "wed-most-sold": "wed_most_sold",
    "wed-team-desk": "wed_team_desk",
}
WEDNESDAY_EXISTING = frozenset({"notebook-chip-strategy"})


def enabled():
    return os.getenv("FPL_WEDNESDAY_REFRESHED", "").lower() == "true"


def active(now):
    return enabled() and now.astimezone(ET).weekday() == 2
