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


def test_warning_priority_reserves_full_cooldown_and_shifts_with_official_utc():
    for offset, expected in [(47, None),(46,"reserve"),(11,"reserve"),(10,"warning-prepare"),(1,"warning-prepare"),(0,"warning"),(-1,None)]:
        at = TARGET-timedelta(minutes=offset)
        result = phase(snapshot(at),at)
        assert (result[0] if result else None) == expected
    march_deadline = datetime(2027,3,16,tzinfo=timezone.utc)
    at = march_deadline-timedelta(hours=1)
    assert at.astimezone(ET).hour == 19 and phase(snapshot(at,march_deadline),at)[0]=="warning"


def test_verified_prep_does_not_send_and_cooldown_cannot_force_early_or_late_warning(tmp_path):
    calls=[]
    def prepare(kind,snap,now,**kw):
        calls.append(("prepare",kind))
        return {"status":"prepared"}
    def publish(kind,snap,now,**kw):
        calls.append(("send",kind))
        return {"status":"sent"}
    args = dict(root=tmp_path,prepare=prepare,publish=publish)
    before = TARGET-timedelta(minutes=9)
    assert tick(snapshot(before),before,clock=lambda:before,cooldown=lambda _:TARGET,**args)["new_posts"]==0
    assert tick(snapshot(TARGET),TARGET,clock=lambda:TARGET,cooldown=lambda _:TARGET+timedelta(minutes=1),**args)["new_posts"]==0
    assert tick(snapshot(TARGET),TARGET,clock=lambda:TARGET,cooldown=lambda _:None,**args)["new_posts"]==1
    late=TARGET+timedelta(minutes=1)
    assert tick(snapshot(late),late,clock=lambda:late,cooldown=lambda _:None,**args) is None
    assert calls==[("prepare","warning"),("send","warning")]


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
    expired = morning + timedelta(hours=3)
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
