"""Five distinct Thursday editions on the regular Eastern clock."""
import os
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
THURSDAY_SLOTS = {
    "thu-ball-box": (3, 8, 0),
    "thu-bonus": (3, 11, 0),
    "thu-goalkeepers": (3, 13, 0),
    "thu-injuries": (3, 17, 0),
    "thu-transfer-decisions": (3, 21, 0),
}
THURSDAY_MODULES = {
    "thu-ball-box": "thu_ball_box",
    "thu-bonus": "thu_bonus",
    "thu-goalkeepers": "thu_goalkeepers",
    "thu-injuries": "thu_injuries",
    "thu-transfer-decisions": "thu_transfer_decisions",
}


def enabled():
    return os.getenv("FPL_THURSDAY_REFRESHED", "").lower() == "true"


def active(now):
    return enabled() and now.astimezone(ET).weekday() == 3


def replaced_legacy_edition(slot, when):
    """Retire only these exact topic duplicates, never historical receipts."""
    if not enabled():
        return False
    return (slot.edition == "bonus-magnets"
            or (slot.edition == "weekly-analysis" and slot.series_day == 7)
            or (slot.edition == "scouting-rotation" and when.astimezone(ET).weekday() == 5))
