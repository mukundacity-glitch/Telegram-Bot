from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from vortex.schedule import SLOT_CRONS, captaincy_due, legacy_slots, resolve_slot


def test_remaining_legacy_slots_have_distinct_times_and_backup_checks():
    from vortex.notebook_slots import BY_KEY
    from vortex.schedule import CHIP_SLOTS, MINI_LEAGUE, REFRESHED_WEEKLY
    from vortex.schedule import WEEKLY_TIMES
    assert len(SLOT_CRONS) == 4 + 2 * len(WEEKLY_TIMES)
    assert set(SLOT_CRONS.values()) == {'elite', 'daily_stats', 'form-minutes-targets', 'review', 'sell', *BY_KEY, *CHIP_SLOTS, MINI_LEAGUE, *REFRESHED_WEEKLY}
    assert {"transfer", "captaincy", "comparison", "buy", "news", "midfielders", "team_analysis", "prices"}.isdisjoint(SLOT_CRONS.values())


def test_scheduled_cron_wins_over_delayed_execution_time():
    delayed = datetime(2026, 10, 19, 21, 1, tzinfo=timezone.utc)
    assert resolve_slot("auto", "0 15 * * 1", delayed) == "elite"


@pytest.mark.parametrize("summer", [False, True])
def test_monday_fdr_uses_eastern_clock_and_never_enables_other_days(summer):
    eastern = ZoneInfo("America/New_York")
    day = datetime(2027, 7, 19, 15, tzinfo=eastern) if summer else datetime(2026, 11, 23, 15, tzinfo=eastern)
    assert day.astimezone(timezone.utc).hour == (19 if summer else 20)
    assert legacy_slots(day)["elite"] == (15, 0)
    assert legacy_slots(day)["daily_stats"] == (19, 30)
    assert resolve_slot("auto", None, day) == "elite"
    assert resolve_slot("auto", "15 15 * * 1", day.replace(minute=15)) == "elite"
    with pytest.raises(ValueError, match="Monday from 15:00"):
        resolve_slot("auto", "0 15 * * 1", day.replace(hour=14, minute=59))
    with pytest.raises(ValueError, match="Monday from 15:00"):
        resolve_slot("elite", None, day.replace(day=day.day + 3))
    assert "elite" not in legacy_slots(day.replace(day=day.day + 3))


def test_manual_auto_outside_exact_time_fails_closed():
    with pytest.raises(ValueError):
        resolve_slot("auto", None, datetime(2026, 10, 16, 20, 6, tzinfo=timezone.utc))


def test_captaincy_only_if_tomorrow_is_deadline_in_eastern():
    now = datetime(2026, 10, 16, 20, 0, tzinfo=timezone.utc)
    tomorrow = [{"id": 7, "deadline_time": "2026-10-17T10:00:00Z", "finished": False}]
    not_tomorrow = [{"id": 7, "deadline_time": "2026-10-18T10:00:00Z", "finished": False}]
    assert captaincy_due(tomorrow, now)
    assert not captaincy_due(not_tomorrow, now)


def test_dst_zone_is_eastern():
    summer = datetime(2026, 6, 1, tzinfo=ZoneInfo("America/New_York"))
    winter = datetime(2026, 12, 1, tzinfo=ZoneInfo("America/New_York"))
    assert summer.utcoffset().total_seconds() == -14400
    assert winter.utcoffset().total_seconds() == -18000

def test_three_extra_slots_use_eastern_and_have_no_conflicts():
    from vortex.schedule import SLOT_HOURS
    assert SLOT_HOURS["daily_stats"] == (19, 30)
    assert "transfer_suggestions" not in SLOT_HOURS
    assert SLOT_CRONS["30 19 * * 1"] == "daily_stats"
    assert SLOT_CRONS["45 19 * * 1"] == "daily_stats"
    assert "projections" not in SLOT_CRONS.values()
    assert "transfer_suggestions" not in SLOT_CRONS.values()
    assert "start_bench" not in SLOT_HOURS
    assert "start_bench" not in SLOT_CRONS.values()
    for weekday in range(7):
        clocks = legacy_slots(datetime(2026, 12, 7 + weekday, 12, tzinfo=ZoneInfo("America/New_York"))).values()
        assert len(set(clocks)) == len(clocks)
    assert all((6, 0) <= when <= (21, 0) for when in SLOT_HOURS.values())


@pytest.mark.parametrize("month,day,utc_hour", [(7, 19, 23), (12, 20, 0)])
def test_weekly_stats_is_monday_19_eastern_in_both_offsets(month, day, utc_hour):
    from datetime import timedelta
    now = datetime(2027, month, day, 19, 30, tzinfo=ZoneInfo("America/New_York"))
    assert now.astimezone(timezone.utc).hour == utc_hour
    assert resolve_slot("auto", "30 19 * * 1", now) == "daily_stats"
    for when in (now - timedelta(minutes=1), now + timedelta(days=1)):
        with pytest.raises(ValueError, match="Monday from 19:30"):
            resolve_slot("auto", "30 19 * * 1", when)
    assert "daily_stats" not in legacy_slots(now + timedelta(days=1))
