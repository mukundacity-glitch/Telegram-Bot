from datetime import datetime, timedelta, timezone

import pytest
from vortex.schedule import legacy_slots, resolve_slot, weekly_board_due
from vortex.graphic_numbers import updated_label
from vortex.sunday_slots import SUNDAY_SLOTS


@pytest.mark.parametrize("date,utc_hour", [((2026,12,13),13),((2027,7,11),12)])
def test_new_sunday_slots_resolve_local_time_and_keep_legacy(monkeypatch,date,utc_hour):
    monkeypatch.setenv("FPL_SUNDAY_REFRESHED","true")
    at=datetime(*date,utc_hour,tzinfo=timezone.utc)
    for key,(_,hour,minute) in SUNDAY_SLOTS.items():
        assert legacy_slots(at)[key]==(hour,minute)
        assert key not in legacy_slots(at+timedelta(days=1))
        assert weekly_board_due(key,at+timedelta(hours=hour-8))
        assert not weekly_board_due(key,at+timedelta(hours=hour-8,seconds=-1))
        assert resolve_slot("auto",f"{minute} {hour} * * 0",at+timedelta(hours=hour-8))==key
    assert {"review","sell"} <= legacy_slots(at).keys()
    assert [updated_label(k) for k in SUNDAY_SLOTS]==["30/32","31/32","32/32"]


def test_missing_sunday_enable_never_posts(monkeypatch):
    monkeypatch.delenv("FPL_SUNDAY_REFRESHED",raising=False)
    assert not SUNDAY_SLOTS.keys()&legacy_slots(datetime(2026,12,13,14,tzinfo=timezone.utc)).keys()


def test_sunday_route_uses_existing_price_and_delivery_guard(monkeypatch):
    from types import SimpleNamespace
    from vortex.wednesday_delivery import ALL_MODULES, check
    monkeypatch.setenv("FPL_SUNDAY_REFRESHED","true")
    monkeypatch.setenv("FPL_NEW_DAILY_PRICES_ENABLED","false")
    at=datetime(2026,12,13,13,tzinfo=timezone.utc)
    due=at+timedelta(days=6)
    snap=SimpleNamespace(fetched_at=at,gameweek=lambda:16,
                         events=[{"id":16,"deadline_time":due.isoformat()}])
    key="sun-defcon-attack"
    assert ALL_MODULES[key]=="sun_defcon_attack"
    assert check(at,snap,key)==due
    with pytest.raises(ValueError,match="eligible Eastern send window"):
        check(at-timedelta(minutes=1),snap,key)
    with pytest.raises(ValueError,match="deadline"):
        check(at,SimpleNamespace(fetched_at=at,gameweek=lambda:16,
                                 events=[{"id":16,"deadline_time":at.isoformat()}]),key)
