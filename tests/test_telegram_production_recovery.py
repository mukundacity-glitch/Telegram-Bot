"""Offline regression gates for the live numbered Telegram recovery lanes."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from vortex import unified_runner as rotation, telegram_spacing
from vortex.syndication import NewsPost, publish_shared, save_journal, load_journal
from vortex.fixture_schedule import EAST


@pytest.fixture
def live_rotation(monkeypatch,tmp_path):
    monkeypatch.setenv("FPL_FIXTURE_LIVE","true")
    monkeypatch.delenv("FPL_FIXTURE_LIVE_START",raising=False)
    for name in ("READY","PENDING","RECEIPTS"):
        monkeypatch.setattr(rotation,name,tmp_path/(name+".json"))
    now = datetime(2026,12,23,14,tzinfo=EAST)
    snapshot = SimpleNamespace(fetched_at=now,gameweek=lambda:17,
        events=[{"id":17,"deadline_time":"2026-12-26T11:00:00Z"}])
    monkeypatch.setattr("vortex.autonomous_schedule.season_id",lambda *_:"2026-27")
    return snapshot,now


def test_rotation_catches_up_after_wednesday_and_does_not_starve_other_posts(live_rotation):
    snapshot,wed = live_rotation
    assert rotation.rotation_action(snapshot,wed) == "research"
    thursday = wed+timedelta(days=1)
    snapshot.fetched_at = thursday
    save_journal(rotation.READY,{"initialized":True,"research":{
        "date":wed.date().isoformat(),"gw":17,"season":"2026-27",
        "checked_at":wed.isoformat()}})
    assert rotation.rotation_action(snapshot,thursday) == "publish"
    identity = rotation.rotation_identity(snapshot,thursday)
    assert identity == "rotation:2026-12-23:GW17"
    save_journal(rotation.RECEIPTS,{identity:{"delivered":True,"discord_delivered":True}})
    assert rotation.rotation_action(snapshot,thursday) is None


def test_rotation_research_gap_deadline_and_uncertain_receipt(live_rotation):
    snapshot,wed = live_rotation
    save_journal(rotation.READY,{"research":{"date":wed.date().isoformat(),
        "gw":17,"season":"2026-27","checked_at":wed.isoformat()}})
    later=wed+timedelta(hours=2,minutes=59)
    snapshot.fetched_at=later
    assert not rotation.rotation_research_valid(snapshot,later,load_journal(rotation.READY))
    later+=timedelta(minutes=1)
    snapshot.fetched_at=later
    assert rotation.rotation_action(snapshot,later)=="publish"
    save_journal(rotation.RECEIPTS,{rotation.rotation_identity(snapshot,later):{"telegram_send_pending":True}})
    assert rotation.rotation_action(snapshot,later) is None
    save_journal(rotation.RECEIPTS,{})
    cutoff=datetime(2026,12,26,5,tzinfo=EAST)
    snapshot.fetched_at=cutoff
    assert rotation.rotation_action(snapshot,cutoff) is None


def test_rotation_retry_interval_and_sunday_cycle(live_rotation):
    snapshot,wed=live_rotation
    row={"attempts":3,"attempted_at":wed.isoformat()}
    assert not rotation.rotation_retry_ready(row,wed+timedelta(minutes=30))
    assert rotation.rotation_retry_ready(row,wed+timedelta(days=1))
    assert not rotation.rotation_retry_ready({"attempts":1,"attempted_at":wed.isoformat()},wed+timedelta(minutes=19))
    sunday=datetime(2026,12,27,14,tzinfo=EAST)
    assert not rotation.rotation_week_claimed({"rotation:2026-12-23:GW17":{"delivered":True}}, {}, sunday)
    assert rotation.rotation_week_claimed({"rotation:2026-12-27:GW18":{"telegram_photo_message_id":123}}, {}, sunday)


def test_distinct_daily_confirmations_with_same_copy_are_not_aliased(tmp_path):
    class Telegram:
        def __init__(self): self.calls=0
        def send_text(self,_): self.calls+=1; return self.calls+100
    class Discord:
        def __init__(self): self.calls=0
        def send(self,_): self.calls+=1; return str(self.calls+200)
    tg,dc=Telegram(),Discord()
    ledger=tmp_path/"deliveries.json"
    def send(identity):
        return publish_shared(NewsPost(identity,"Price Changes","0 rises; 0 falls. #FPL",17),ledger,tg,dc)
    first=send("daily-price-confirmed-20261223T1200Z")
    second=send("daily-price-confirmed-20261224T1200Z")
    alias=send("daily-price-confirmed-20261224T1215Z")
    assert (tg.calls,dc.calls)==(2,2)
    assert first["telegram_message_id"]!=second["telegram_message_id"]
    assert alias["telegram_message_id"]==second["telegram_message_id"]
    assert alias["discord_delivered_at"]==second["discord_delivered_at"]


@pytest.mark.parametrize("ledger",["deadline_market_receipts.json","transferdesk_receipts.json"])
def test_cooldown_seed_includes_anchored_receipts(monkeypatch,tmp_path,ledger):
    monkeypatch.setenv("FPL_TELEGRAM_SPACING","true")
    monkeypatch.setattr(telegram_spacing,"STATE",tmp_path)
    monkeypatch.setattr(telegram_spacing,"COOLDOWN",tmp_path/"spacing.json")
    now=datetime(2026,12,23,14,tzinfo=EAST)
    save_journal(tmp_path/ledger,{"edition":{"delivered":True,"telegram_message_id":10,
        "telegram_delivered_at":now.isoformat()}})
    assert telegram_spacing.blocked_until(now+timedelta(minutes=30))==now+timedelta(minutes=45)
    assert telegram_spacing.blocked_until(now+timedelta(minutes=45)) is None


def test_rotation_waiting_research_and_orphaned_partial_do_not_claim_pass(live_rotation):
    snapshot,wed=live_rotation
    save_journal(rotation.READY,{"research":{"date":wed.date().isoformat(),
        "gw":17,"season":"2026-27","checked_at":wed.isoformat()}})
    later=wed+timedelta(hours=2)
    snapshot.fetched_at=later
    assert rotation.rotation_action(snapshot,later) is None
    later+=timedelta(hours=1)
    snapshot.fetched_at=later
    save_journal(rotation.RECEIPTS,{rotation.rotation_identity(snapshot,later):{"telegram_photo_message_id":123}})
    assert rotation.rotation_action(snapshot,later) is None


def test_rotation_recovery_thursday_dispatches_once_without_using_legacy_filters(monkeypatch,live_rotation):
    from vortex import scheduled_dispatch as dispatcher
    snapshot,wed=live_rotation
    thursday=wed+timedelta(days=1)
    snapshot.fetched_at=thursday
    save_journal(rotation.READY,{"research":{"date":wed.date().isoformat(),
        "gw":17,"season":"2026-27","checked_at":wed.isoformat()}})
    monkeypatch.setattr(dispatcher,"blocked_until",lambda _:None)
    calls=[]
    def send(**kwargs):
        calls.append(kwargs)
        kwargs["audit_rows"].append({"status":"POSTED"})
        return {"sent":1}
    monkeypatch.setattr(dispatcher,"run_news",send)
    monkeypatch.setattr(rotation,"rotation_priority_clear",lambda *_:False)
    assert dispatcher.rotation_recovery_tick(snapshot,thursday,clock=lambda:thursday) is None
    assert calls==[]
    monkeypatch.setattr(rotation,"rotation_priority_clear",lambda *_:True)
    report=dispatcher.rotation_recovery_tick(snapshot,thursday,clock=lambda:thursday)
    assert report["status"]=="rotation-published" and report["new_posts"]==1
    assert len(calls)==1 and calls[0]["pending_only"] is False
    monkeypatch.setattr(dispatcher,"blocked_until",lambda _:thursday+timedelta(minutes=20))
    assert dispatcher.rotation_recovery_tick(snapshot,thursday,clock=lambda:thursday) is None
    assert len(calls)==1


def test_rotation_priority_guard_preserves_due_and_upcoming_protected_board(monkeypatch,live_rotation,tmp_path):
    from vortex import fixture_dispatch
    snapshot,wed=live_rotation
    monkeypatch.setattr(fixture_dispatch,"select",lambda *a,**k:((0,wed,17,"wed-team-desk",wed+timedelta(hours=1)),[],None))
    assert not rotation.rotation_priority_clear(snapshot,wed,tmp_path)
    monkeypatch.setattr(fixture_dispatch,"select",lambda *a,**k:(None,[
        {"number":10,"status":"planned","at":(wed+timedelta(minutes=30)).isoformat()}],None))
    assert not rotation.rotation_priority_clear(snapshot,wed,tmp_path)
    monkeypatch.setattr(fixture_dispatch,"select",lambda *a,**k:(None,[],None))
    assert rotation.rotation_priority_clear(snapshot,wed,tmp_path)
