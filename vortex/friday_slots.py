"""The approved Friday board; unassigned regular slots stay open."""
import os
from zoneinfo import ZoneInfo

ET=ZoneInfo("America/New_York")
FRIDAY_SLOTS={"fri-season-against":(4,8,0)}
FRIDAY_MODULES={"fri-season-against":"fri_season_against"}


def active(now):
    return os.getenv("FPL_FRIDAY_REFRESHED","").lower()=="true" and now.astimezone(ET).weekday()==4
