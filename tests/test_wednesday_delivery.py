from datetime import datetime, timedelta
from types import SimpleNamespace
from PIL import Image
import pytest
from vortex import schedule, wednesday_delivery as wed
from vortex.graphic_numbers import updated_label
from vortex.migrated_reports import gap_available

WED = datetime(2026,12,9,17,tzinfo=schedule.TIMEZONE)
EXPECTED={"notebook-chip-strategy": (8,0),"wed-fixture-guide": (11,0),
          "wed-most-sold": (17,0), "wed-team-desk": (21,0)}


def test_filled_wednesday_exact_slots_no_legacy_duplicates(monkeypatch):
    assert "sell" in schedule.legacy_slots(WED)
    monkeypatch.setenv("FPL_WEDNESDAY_REFRESHED","true")
    assert schedule.legacy_slots(WED)==EXPECTED
    assert "sell" in schedule.legacy_slots(WED+timedelta(days=1))
    assert [updated_label(k) for k in wed.MODULES]==["15/32","16/32","17/32"]
    assert not gap_available({},WED)
    assert schedule.resolve_slot("auto","0 17 * * 3",WED)=="wed-most-sold"
    with pytest.raises(ValueError,match="due queue"):
        schedule.resolve_slot("wed-most-sold",None,WED)
    with pytest.raises(ValueError,match="not active"):
        schedule.resolve_slot("auto","0 17 * * 3",WED+timedelta(days=1))


def snapshot(at=WED):
    return SimpleNamespace(fetched_at=at,gameweek=lambda:15,
                           events=[{"id":15,"deadline_time":(WED+timedelta(days=3)).isoformat()}])


def write_sample(board,snap,path):
    Image.new("RGB",(7680,4320),"#0a2349").save(path)


def sample_board(snap,now):
    return {"title":"Most Sold","caption":"Market report.\n#FPL #GW15 #FPLVortex",
            "facts":{"gw":15,"players":[1,2]}}


def test_preview_does_not_contact_platforms_or_write_receipts(tmp_path,monkeypatch):
    monkeypatch.setattr(wed,"publish_shared",lambda *a,**kw:pytest.fail("Unexpected post"))
    path=wed.publish("wed-most-sold",snapshot(),WED,journal=tmp_path/"deliveries.json",assets=tmp_path,
                      preview=True,build=sample_board,render=write_sample)
    assert not (tmp_path/"deliveries.json").exists()
    with Image.open(path) as im:
        assert im.size==(7680,4320) and im.info["vortex_graphic_number"]=="16/32"


def test_scheduled_board_uses_both_transports_once_with_stable_original(tmp_path,monkeypatch):
    monkeypatch.setenv("FPL_WEDNESDAY_REFRESHED","true")
    journal = tmp_path/"deliveries.json"
    posts=[]
    def transport(post,path,*args,**kw):
        posts.append(post)
        result={"delivered":True,"discord_delivered":True}
        wed.save_journal(path,{post.identity:result})
        return result
    monkeypatch.setattr(wed,"publish_shared",transport)
    for m in (0,15):
        dt=WED+timedelta(minutes=m)
        assert wed.publish("wed-most-sold",snapshot(dt),dt,journal=journal,assets=tmp_path,
            telegram=object(),discord=object(),clock=lambda:dt,build=sample_board,render=write_sample)==0
    assert len(posts)==1 and posts[0].identity=="2026-12-09:wed-most-sold"
    assert posts[0].telegram_document and posts[0].caption.startswith("16/32")
