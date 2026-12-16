from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PIL import Image
from vortex import sun_rank_climb as mod


def sample():
    teams={i:dict(short_name=s, code=100+i) for i,s in enumerate(["AAA","BBB","CCC","DDD"],1)}
    fixtures=[]
    for w in range(1,7):
        for a,b,d1,d2 in [(1,2,2,5 if w<3 else 2),(3,4,3,3)]:
            fixtures.append(dict(event=w, team_h=a,team_a=b,id=len(fixtures)+1, team_h_difficulty=d1,team_a_difficulty=d2))
    return SimpleNamespace(gameweek=lambda:1,teams=teams,events=[dict(id=w) for w in range(1,7)],fixtures=fixtures)


def test_three_pairs_and_no_blank_mask():
    s=sample()
    s.fixtures[-1]["event"]=5  # Extra GW5 game cannot hide the GW6 blank.
    with patch.object(mod,"updated_label",return_value="32/32"):
        board=mod.build(s,None)
    a,b=board["facts"]["clubs"]
    assert a["club"]=="AAA" and a["blocks"]==[2,2,2]
    assert b["club"]=="BBB" and b["blocks"]==[5,2,2]
    assert b["weeks"][0][0][1:]==("AAA","A",5)
    assert len([w for w in board["caption"].split() if w.startswith("#") and not w[1:].isdigit()])==3


def test_short_horizon_and_missing_fdr_stop():
    s=sample(); s.events.pop()
    with pytest.raises(ValueError,match="Six upcoming"):
        mod.build(s,None)
    s=sample(); s.fixtures[0]["team_h_difficulty"]=None
    with pytest.raises(ValueError,match="FDR"):
        mod.build(s,None)


def test_native_landscape(tmp_path):
    s=sample()
    with patch.object(mod,"updated_label",return_value="32/32"),patch.object(mod,"_asset",side_effect=lambda key:(key,Image.new("RGBA",(64,64),"red"))):
        path=mod.render(mod.build(s,None),s,tmp_path/"plan.png")
    with Image.open(path) as graphic:
        assert graphic.size==(7680,4320) and graphic.info["vortex_graphic_number"]=="32/32"


def test_featured_portrait_uses_available_player_from_featured_club(tmp_path):
    s=sample()
    s.players=[dict(id=1,team=1,status="a",minutes=700,code=1001,name="Trusted"),
               dict(id=2,team=1,status="i",minutes=1300,code=1002,name="Injured"),
               dict(id=3,team=2,status="a",minutes=1500,code=1003,name="Other")]
    s.name=lambda p:p["name"]
    s.photo_code=lambda p:p["code"]
    with patch.object(mod,"updated_label",return_value="32/32"),patch.object(mod,"_asset",side_effect=lambda key:(key,Image.new("RGBA",(64,64),"red"))) as media:
        board=mod.build(s,None)
        assert board["facts"]["hero"]==dict(name="Trusted",photo=1001)
        mod.render(board,s,tmp_path/"featured.png")
    media.assert_any_call(("photo",1001))


def test_transfer_review_uses_earliest_best_pair():
    from vortex.numbered_copy import manager_copy
    board = mod.build(sample(), None)
    copy = manager_copy(mod.KEY, board["caption"])
    assert "5.00 → 2.00 → 2.00" in copy and "before GW3" in copy
    assert len(copy) <= 280


def test_each_fixture_counts_once_in_double():
    s = sample()
    s.fixtures.append(dict(id=99,event=1,team_h=1,team_a=3,
                           team_h_difficulty=3,team_a_difficulty=5))
    lead = mod.build(s,None)["facts"]["clubs"][0]
    assert lead["mean"] == 15/7
    assert lead["blocks"][0] == 7/3
