"""The approved Friday board; unassigned regular slots stay open."""
import os
from datetime import date
from zoneinfo import ZoneInfo

ET=ZoneInfo("America/New_York")
FRIDAY_SLOTS={"fri-season-against":(4,8,0),"fri-fh-spotlight":(4,11,0),"fri-transfer-radar":(4,11,45),"fri-fixture-run":(4,17,0),"fri-keeper-spotlight":(4,21,0)}
FRIDAY_MODULES={"fri-season-against":"fri_season_against","fri-fh-spotlight":"fri_fh15","fri-transfer-radar":"friday_decisions","fri-fixture-run":"fri_fixture_run","fri-keeper-spotlight":"fri_keeper_spotlight"}
GW15_SPOTLIGHT_DATE=date(2026,12,11)


def active(now):
    return os.getenv("FPL_FRIDAY_REFRESHED","").lower()=="true" and now.astimezone(ET).weekday()==4



def eligible(key, now):
    if key == "fri-transfer-radar":
        return False  # Only released through the live fixture queue.
    return active(now) and (key != "fri-fh-spotlight" or now.astimezone(ET).date()==GW15_SPOTLIGHT_DATE)
