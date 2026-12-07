"""Friday #24 is the owner's exact board, not a live projection or next-week replay."""
from datetime import datetime,timedelta
from types import SimpleNamespace

import pytest
from PIL import Image

from vortex import schedule, wednesday_delivery
from vortex.fri_fh15 import CAPTION, ROWS, build, render
from vortex.graphic_numbers import updated_label

FRI=datetime(2026,12,11,11,tzinfo=schedule.TIMEZONE)
KEY="fri-fh-spotlight"


def snapshot(at=FRI):
    teams={r[2]:{"short_name":r[2]} for r in ROWS}
    pos={"DEF":2,"MID":3,"FWD":4}
    return SimpleNamespace(
        fetched_at=at, gameweek=lambda:15, teams=teams,
        players=[{"id":i,"team":t,"element_type":pos[p]} for i,_,t,p,*_ in ROWS],
        events=[{"id":15,"deadline_time":(FRI+timedelta(hours=21,minutes=30)).isoformat()}],
        fixtures_for_gameweek=lambda p,g:[(r[4],r[5],3,1) for r in ROWS if r[0]==p["id"]],
    )


def test_exact_owner_caption_order_and_projections():
    board=build(snapshot(),FRI)
    assert board["caption"]==(
        "My FH15 model projects 60.4 points with Haaland (C). Groß (5.1 xPts), Barnes (5.0) and "
        "Gibbs-White (4.9) make the cut, but no United attackers. Would you trust the numbers or "
        "triple up on United? #FPL #FPLCommunity #FPLVortex"
    )==CAPTION
    assert [r[1] for r in board["facts"]["rows"]]==[
        "Erling Haaland","Alexander Isak","Pascal Groß","Gabriel Magalhães","Harvey Barnes",
        "Morgan Gibbs-White","Thierno Barry","Maxim De Cuyper","Florian Wirtz","Lewis Hall",
    ]
    assert board["facts"]["squad_xpts"]=="60.4"
    assert len(ROWS)==10 and ROWS[0][-1]=="CAPTAIN" and ROWS[1][-1]=="VICE CAPT."


def test_wrong_gameweek_or_changed_fixture_is_held():
    s=snapshot()
    s.fixtures_for_gameweek=lambda *_:[("NEW","A",5,1)]
    with pytest.raises(ValueError,match="fixtures"):
        build(s,FRI)
    s=snapshot();s.gameweek=lambda:16
    with pytest.raises(ValueError,match="GW15"):
        build(s,FRI)


def test_only_the_approved_friday_enters_the_due_queue(monkeypatch):
    monkeypatch.setenv("FPL_FRIDAY_REFRESHED","true")
    assert schedule.legacy_slots(FRI)[KEY]==(11,0)
    assert schedule.resolve_slot("auto","0 11 * * 5",FRI)==KEY
    assert updated_label(KEY)=="24/32"
    following=FRI+timedelta(days=7)
    assert KEY not in schedule.legacy_slots(following)
    with pytest.raises(ValueError,match="not active"):
        schedule.resolve_slot("auto","0 11 * * 5",following)


def test_preserves_exact_caption_and_native_png_on_both_transports(tmp_path,monkeypatch):
    monkeypatch.setenv("FPL_FRIDAY_REFRESHED","true")
    journal=tmp_path/"delivery.json"
    posted=[]
    def capture(post,*args,**kwargs):
        posted.append(post)
        return {"delivered":True,"discord_delivered":True}
    monkeypatch.setattr(wednesday_delivery,"publish_shared",capture)
    assert wednesday_delivery.publish(KEY,snapshot(),FRI,journal=journal,assets=tmp_path,
               telegram=object(),discord=object(),clock=lambda:FRI,build=build,render=render)==0
    assert len(posted)==1 and posted[0].caption=="24/32 • "+CAPTION and posted[0].telegram_document
    assert posted[0].identity=="2026-12-11:fri-fh-spotlight"
    with Image.open(posted[0].image) as image:
        assert image.size==(7680,4320) and image.info["vortex_graphic_number"]=="24/32"
