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


def test_late_daily_price_recovery_respects_protected_slots_and_releases_failed_queue(monkeypatch,tmp_path):
    from vortex import fixture_dispatch
    from vortex.daily_price_schedule import tick
    monkeypatch.setattr(fixture_dispatch,"live_enabled",lambda _:True)
    at=datetime(2026,12,23,14,tzinfo=EAST)
    snapshot=SimpleNamespace(fetched_at=at)
    calls=[]
    def publish(*args,**kwargs):
        calls.append(True)
        return {"status":"partial","new_telegram":False}
    args=dict(root=tmp_path,clock=lambda:at,prepare=lambda *a,**k:None,
              publish=publish,cooldown=lambda _:None)
    monkeypatch.setattr(fixture_dispatch,"protected_slots_clear",lambda *_:False)
    assert tick(snapshot,at,**args) is None and not calls
    monkeypatch.setattr(fixture_dispatch,"protected_slots_clear",lambda *_:True)
    assert tick(snapshot,at,**args) is None and calls==[True]
    args["publish"]=lambda *a,**k:{"status":"partial","new_telegram":True}
    assert tick(snapshot,at,**args)["status"]=="price-reserved"


def test_round_specific_receipt_does_not_claim_next_gameweek(tmp_path):
    from datetime import date
    from vortex.fixture_schedule import received_from_journals,plan_cycle,eastern_at
    from vortex.fixture_dispatch import claim
    start=date(2026,12,20)
    wed=date(2026,12,23)
    friday=date(2026,12,25)
    stamp=eastern_at(wed,12)
    row={"delivered":True,"discord_delivered":True,"telegram_message_id":11,
         "discord_message_id":"22","telegram_delivered_at":stamp.isoformat(),
         "discord_delivered_at":stamp.isoformat(),"gameweek":16}
    receipts={f"{wed}:wed-team-desk":row}
    save_journal(tmp_path/"deliveries.json",receipts)
    found=received_from_journals(tmp_path)
    assert found[(17,"gw16")]==stamp
    events=[{"id":16,"deadline_time":eastern_at(wed,18).isoformat()},
            {"id":17,"deadline_time":eastern_at(date(2026,12,26),6).isoformat()}]
    fixtures=[{"id":1,"event":16,"kickoff_time":eastern_at(wed,19).isoformat()},
              {"id":2,"event":17,"kickoff_time":eastern_at(date(2026,12,26),10).isoformat()}]
    plan=plan_cycle(events,fixtures,start,confirmed_sent=found)
    items={r["gameweek"]:r for r in plan["items"] if r["number"]==17}
    assert items[16]["status"]=="sent" and items[17]["status"]=="planned"
    assert claim(receipts,start,friday,"wed-team-desk",gameweek=17) is None
    assert claim(receipts,start,wed,"wed-team-desk",gameweek=17)=="done"


def test_stale_market_manifest_rebuilds_only_if_no_receipt(monkeypatch,tmp_path):
    from vortex import deadline_market as market
    from hashlib import sha256
    at=datetime(2026,12,23,14,tzinfo=EAST)
    cutoff=at+timedelta(hours=3)
    snapshot=SimpleNamespace(gameweek=lambda:17)
    monkeypatch.setattr(market,"season_id",lambda *_:"2026-27")
    monkeypatch.setattr(market,"publication_key",lambda *_:"value")
    monkeypatch.setattr(market,"opportunities",lambda *a:[("early",at-timedelta(hours=3),cutoff)])
    monkeypatch.setattr(market,"blocked_until",lambda _:None)
    monkeypatch.setattr(market,"live_enabled_for_market",lambda _:True)
    state=tmp_path/"state"
    folder=tmp_path/"outbox/assets"
    folder.mkdir(parents=True)
    old=folder/"old.png"
    old.write_bytes(b"old")
    identity="market-vortex:2026-27:GW17:early"
    manifest={"caption":"old","asset":old.name,"digest":sha256(old.read_bytes()).hexdigest(),
              "name":"Early Market Odds","prepared":(at-timedelta(hours=3)).isoformat()}
    path=state/"deadline_market_2026-27.json"
    save_journal(path,{identity:manifest})
    calls=[]
    def forecast(_):
        calls.append("forecast")
        return ([{"team":"ARS","cs":40,"source":"M"}],1,1)
    monkeypatch.setattr(market,"forecast",forecast)
    monkeypatch.setattr("vortex.deadline_market_graphic.render",lambda rows,gw,name,asset,live:asset.write_bytes(b"fresh"))
    monkeypatch.setattr(market,"publish_shared",lambda *a,**k:{"delivered":True,"discord_delivered":True})
    report=market.tick(snapshot,at,tmp_path,{},lambda:None,lambda:None,clock=lambda:at)
    assert report["new_posts"]==1 and calls==["forecast"]
    save_journal(path,{identity:manifest})
    save_journal(state/"deadline_market_receipts.json",{identity:{"delivered":True,"telegram_message_id":99}})
    assert market.tick(snapshot,at,tmp_path,{},lambda:None,lambda:None,clock=lambda:at) is None
    assert calls==["forecast"] and old.read_bytes()==b"old"


def test_live_rotation_publisher_keeps_wednesday_identity_and_accepts_once(monkeypatch,live_rotation,tmp_path):
    from PIL import Image
    from PIL.PngImagePlugin import PngInfo
    from vortex.rotation_planner import RotationPlan
    snapshot,wed=live_rotation
    thursday=wed+timedelta(days=1)
    snapshot.fetched_at=thursday
    save_journal(rotation.READY,{"initialized":True,"research":{"date":wed.date().isoformat(),
        "gw":17,"season":"2026-27","checked_at":wed.isoformat()}})
    monkeypatch.setattr(rotation,"ROTATION_IMAGES",tmp_path/"images.json")
    monkeypatch.setattr(rotation,"NEWS_OUTPUT",tmp_path/"art")
    monkeypatch.setattr(rotation,"rotation_priority_clear",lambda *_:True)
    monkeypatch.setattr(telegram_spacing,"blocked_until",lambda _:None)
    monkeypatch.setattr("vortex.rotation_planner.build_rotation_plan",
        lambda s,at:RotationPlan(f"rotation:{at.date()}:GW17","Rotation Planner",
            "Rotation Planner\nVerified fixtures.\n#FPL #GW17 #RotationPlanner",17,(17,),()))
    def render(plan,path):
        assert plan.identity=="rotation:2026-12-23:GW17"
        meta=PngInfo()
        meta.add_text("vortex_graphic_number","13/32")
        Image.new("1",(7680,4320)).save(path,pnginfo=meta)
    monkeypatch.setattr("vortex.rotation_u8.render_rotation_8k",render)
    class Telegram:
        calls=0
        def send_shared_document(self,*args):
            self.calls+=1
            return 123
    class Discord:
        calls=0
        def send(self,post):
            self.calls+=1
            return "456"
    tg,dc=Telegram(),Discord()
    args=dict(snapshot=snapshot,telegram=tg,discord=dc,now=thursday,drain=True,
              live_clock=lambda:thursday)
    assert rotation.run(**args)["sent"]==1
    assert rotation.run(**args)["sent"]==0
    assert (tg.calls,dc.calls)==(1,1)
    rows=load_journal(rotation.RECEIPTS)
    assert set(rows)=={"rotation:2026-12-23:GW17"}
    assert rows["rotation:2026-12-23:GW17"]["telegram_message_id"]==123
