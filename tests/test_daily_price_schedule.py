from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from vortex.daily_price_schedule import phase, tick

ET = ZoneInfo("America/New_York")
ZERO = datetime(2026,12,8,tzinfo=timezone.utc)
TARGET = ZERO-timedelta(hours=1)


def snapshot(now, deadline=ZERO):
    return SimpleNamespace(fetched_at=now, game_config={
        "settings": {"price_change_deadlines": [deadline.isoformat()]},
        "status": {"price_change_last_updated": now.isoformat()},
    })


def test_retired_warning_never_reserves_or_sends(tmp_path):
    def never(*a, **k):
        raise AssertionError("Retired warning must not prepare or send")
    for deadline in (ZERO, datetime(2027, 3, 16, tzinfo=timezone.utc)):
        target = deadline - timedelta(hours=1)
        for offset in (47, 46, 11, 10, 1, 0, -1):
            at = target - timedelta(minutes=offset)
            assert phase(snapshot(at, deadline), at) is None
            assert tick(snapshot(at, deadline), at, root=tmp_path,
                        clock=lambda: at, prepare=never, publish=never,
                        cooldown=lambda _: None) is None


def test_no_confirmed_receipts_does_not_starve_old_heartbeat(tmp_path):
    at=datetime(2026,12,8,5,0,tzinfo=ET)
    next_day=ZERO+timedelta(days=1)
    result=tick(snapshot(at,next_day),at,root=tmp_path,clock=lambda:at,
                prepare=lambda *a,**k: None, publish=lambda *a,**k:{"status":"already-sent"},cooldown=lambda _:None)
    assert result is None


def test_confirmed_can_recover_a_missed_hour_without_moving_the_target(monkeypatch):
    from vortex import fixture_dispatch

    monkeypatch.setattr(fixture_dispatch, "live_enabled", lambda _: True)
    morning = datetime(2026, 12, 8, 7, tzinfo=ET)
    deadline = ZERO + timedelta(days=1)
    delayed = morning + timedelta(minutes=75)
    assert phase(snapshot(morning, deadline), morning) == ("confirmed", morning)
    assert phase(snapshot(delayed, deadline), delayed) == ("confirmed", morning)
    assert phase(snapshot(morning + timedelta(minutes=165), deadline), morning + timedelta(minutes=165)) == ("confirmed", morning)
    recovered = morning + timedelta(hours=3)
    assert phase(snapshot(recovered, deadline), recovered) == ("confirmed", morning)
    expired = morning + timedelta(hours=11)
    assert phase(snapshot(expired, deadline), expired) is None

def test_confirmed_recovery_respects_cooldown_and_releases_queue(tmp_path, monkeypatch):
    from vortex import fixture_dispatch
    monkeypatch.setattr(fixture_dispatch, "live_enabled", lambda _: True)
    at = datetime(2026, 12, 8, 9, 30, tzinfo=ET)
    deadline = ZERO + timedelta(days=1)
    calls = []
    def publish(kind, *args, **kwargs):
        calls.append(kind)
        return {"status": "sent"}
    kwargs = dict(root=tmp_path, clock=lambda: at, prepare=lambda *a, **k: None, publish=publish)
    assert tick(snapshot(at, deadline), at, cooldown=lambda _: at+timedelta(minutes=15), **kwargs) is None
    assert calls == []
    assert tick(snapshot(at, deadline), at, cooldown=lambda _: None, **kwargs)["new_posts"] == 1
    assert calls == ["confirmed"]
