from collections import Counter
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from PIL import Image

from vortex.autonomous_content import build as build_edition
from vortex.deadline_priority import VALUE_BOARD
from vortex.editorial_inputs import RequiredInput
from vortex.fpl import FplSnapshot
from vortex.outbox import validate
from vortex.value_xi import build, MODEL_LABEL, OFFICIAL_LABEL, projection_rows
from vortex.value_xi_board import render
from vortex.wildcard import QUOTAS

NOW=datetime.now(timezone.utc)
DEADLINE=NOW+timedelta(days=1)
GW=15


@pytest.fixture
def inputs(monkeypatch):
    monkeypatch.delenv("FPL_EDITORIAL_MODEL_URL",raising=False)
    monkeypatch.delenv("FPL_XPTS_SNAPSHOT_URL",raising=False)
    teams={t:{"code":t,"short_name":f"T{t:02d}","name":f"Team {t}"} for t in range(1,17)}
    fixtures=[{"id":100+t,"event":GW,"team_h":t,"team_a":t+1,"team_h_difficulty":2,
               "team_a_difficulty":3,"kickoff_time":(DEADLINE+timedelta(hours=2)).isoformat()}
              for t in range(1,16,2)]
    fixtures += [{"id":f*100+t,"event":f,"finished":True,"team_h":t,"team_a":t+1}
                 for f in range(1,8) for t in range(1,16,2)]
    players=[dict(id=(pos*100+t),team=t,code=pos*100+t,element_type=pos,
                  web_name=f"Player {pos}.{t}",now_cost=50+(t%4)*9,status="a",starts=7,minutes=630,
                  chance_of_playing_next_round=100,ep_next=str(2+(t%9)/2+pos*.16),transfers_in_event=(20000-t*377-pos))
             for pos in QUOTAS for t in teams]
    return FplSnapshot(players,teams,[{"id":GW,"is_next":True,"deadline_time":DEADLINE.isoformat()}],
                       fixtures,NOW), SimpleNamespace(session=None)


def test_protected_value_uses_legal_best_xi_with_market_and_no_personal_movements(inputs,monkeypatch):
    s,e=inputs
    monkeypatch.setenv("FPL_PROTECT_GAMEWEEK_DEADLINE","true")
    plan=build_edition(VALUE_BOARD,s,NOW,e)
    d=plan.extra
    assert plan.kind=="value_xi" and d["method"]==OFFICIAL_LABEL
    assert Counter(r["element_type"] for r in plan.players)==QUOTAS
    assert max(Counter(r["team"] for r in plan.players).values())<=3
    assert d["cost"]<=1000 and len(d["xi"])==11 and len(d["bench"])==4
    assert d["captain"] in d["xi"] and d["vice"] in d["xi"] and d["captain"]!=d["vice"]
    assert {str(i) for i in QUOTAS}==set(d["trends"])
    assert all(d["values"][str(p)]["bought"]>0 for p in d["trends"].values())
    assert round(sum(d["values"][str(p)]["points"] for p in d["xi"]+[d["captain"]]),2)==d["total"]
    assert "hypothetical" not in plan.caption and "personal account moves" in plan.caption


def test_model_matches_exact_fixtures_or_keeps_one_official_scale(inputs):
    s,e=inputs
    first={'gw':GW,'fixture_id':101,'xpts':5.2}
    double=[{'id':101},{'id':102}]
    assert projection_rows({"players":{"101":{"fixtures":[first,first]}}},101,GW,double) is None
    model={"gw":GW,"generated_at":NOW.isoformat(),"model_version":"TEST",
           "methodology_url":"https://example.org/method","players":{
               str(p["id"]):{"fixtures":[{"gw":GW,"fixture_id":100+p["team"]-(p["team"]%2==0),
                                           "xpts":3.0+p["element_type"]}]} for p in s.players}}
    assert build(VALUE_BOARD,s,NOW,e,model=model).extra["method"] == MODEL_LABEL
    model["players"] = {"101":model["players"]["101"]}
    assert build(VALUE_BOARD,s,NOW,e,model=model).extra["method"] == OFFICIAL_LABEL


def test_no_upcoming_deadline_no_value_board(inputs):
    s,e=inputs
    with pytest.raises(RequiredInput):
        build(VALUE_BOARD,s,DEADLINE,e)


def test_original_png_and_protected_outbox_contract(inputs,tmp_path):
    s,e=inputs
    plan=build(VALUE_BOARD,s,NOW,e)
    image=Image.new("RGBA",(42,42),"#35d7fa")
    path=render(plan,s,tmp_path/"outbox/assets/value.png",crest_fetch=lambda _:image,portrait_fetch=lambda _:image)
    with Image.open(path) as png:
        assert png.size==(7680,4320) and png.info["vortex_edition"]=="value-xi"
    import vortex.outbox as outbox
    old=outbox.allowed
    try:
        outbox.allowed=lambda _:True
        record={"edition":"value-board","task":"task1","season":"2026-27","gameweek":GW,
                "generated_at":NOW.isoformat(),"publish_at":NOW.isoformat(),
                "deadline":(DEADLINE-timedelta(minutes=90)).isoformat(),"qa_passed":True,
                "pre_deadline":True,"sources":["FPL"],"caption":plan.caption,
                "facts":{"extra":plan.extra},"images":["outbox/assets/value.png"]}
        assert validate(record,tmp_path,NOW)[1]==[path]
        record["deadline"]=DEADLINE.isoformat()
        with pytest.raises(ValueError,match="protected FPL cutoff"):
            validate(record,tmp_path,NOW)
    finally:
        outbox.allowed=old
