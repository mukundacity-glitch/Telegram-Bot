from datetime import datetime,timedelta,timezone
from types import SimpleNamespace

from PIL import Image

from vortex import deadline_market as desk
from vortex.deadline_market_graphic import render
from vortex.odds_model import most_likely_score


def et(hour,minute=0,day=12):
    return datetime(2026,12,day,hour,minute,tzinfo=desk.ET)


def snapshot():
    return SimpleNamespace(gameweek=lambda:15,
        events=[{"id":15,"deadline_time":et(8,30).isoformat()}],
        fixtures=[{"id":11,"event":14,"finished":True,"kickoff_time":et(13,day=6).isoformat()}],
        teams={1:{"short_name":"ARS","code":3},2:{"short_name":"LIV","code":14}})


def test_final_has_minimum_wait_and_minimum_edit_buffer():
    s=snapshot()
    slots=desk.opportunities(s,et(7),{},{"confirmed_at":et(6,30).isoformat()})
    assert slots==[("final",et(7,15),et(7,30))]
    assert not desk.opportunities(s,et(7,30),{},{"confirmed_at":et(6,30).isoformat()})
    assert desk.opportunities(s,et(7),{},{"at":et(6,30).isoformat(),"status":"delivered"}) == [("final",et(6,45),et(7,30))]


def test_early_four_hours_and_night_deferral():
    assert desk.early_target(et(17))==et(21)
    assert desk.early_target(et(18))==et(6,day=13)
    s=snapshot()
    s.fixtures[0]["kickoff_time"]=et(11,day=11).isoformat()
    state={}
    assert desk.observe_close(s,15,et(14,day=11),state)==et(14,day=11)
    assert desk.observe_close(s,15,et(15,day=11),state)==et(14,day=11)
    assert desk.opportunities(s,et(16,day=11),state,{})[0][:2]==("early",et(18,day=11))


def test_scoreline_flips_by_team_and_needs_market_coverage():
    s=snapshot()
    score=most_likely_score(2.5,.9)
    assert score["model_score"]==[2,0] and 0<score["model_score_pct"]<100
    rows,covered,total=desk.table(s,[{"id":1,"team_h":1,"team_a":2}],{1:{**score,
           "home_goals":2.5,"away_goals":.9,"home_cs":41,"away_cs":8}})
    assert (covered,total)==(1,1)
    assert [r["score"] for r in rows]==["2–0","0–2"]
    assert rows[0]["prob"]==rows[1]["prob"]


def test_native_portrait(monkeypatch,tmp_path):
    s=snapshot()
    m=most_likely_score(1.6,.8)
    fx=[{"id":i,"team_h":1,"team_a":2} for i in range(10)]
    rows,_,_=desk.table(s,fx,{i:{**m,"home_goals":1.6,"away_goals":.8,
                                "home_cs":45,"away_cs":20} for i in range(9)})
    monkeypatch.setattr("vortex.deadline_market_graphic._crest",
                        lambda code:(code,Image.new("RGBA",(80,80),"steelblue")))
    p=render(rows,15,"final",tmp_path/"forecast.png",et(7,30),preview=True)
    with Image.open(p) as im:
        assert im.size==(4320,7680) and im.info["vortex_graphic_number"]=="29/32"


def test_solio_is_used_only_for_uncovered_fixtures(monkeypatch):
    s=snapshot()
    s.fixtures=[{"id":n,"event":15,"team_h":1,"team_a":2} for n in (50,51,52)]
    model={"home_goals":1.9,"away_goals":1.2,"home_cs":30,"away_cs":15}
    market={**model,**most_likely_score(1.9,1.2)}
    calls=[]
    monkeypatch.setattr("vortex.market_odds.verified_match_odds",lambda *_:{50:market,52:{"home_goals":None}})
    def fallback(snap,fixtures):
        calls.extend(f["id"] for f in fixtures)
        # The source for fixture 50 is already better and must not be overwritten.
        return {50:{**model,"home_goals":2.8},51:model}
    monkeypatch.setattr("vortex.solio.solio_match_projections",fallback)
    monkeypatch.setattr("vortex.odds_recovery.recover",lambda *_: {})
    rows,covered,total=desk.forecast(s)
    assert calls==[51,52]
    assert (covered,total)==(2,3)
    assert sorted(r["source"] or "-" for r in rows)==["-","-","M","M","S","S"]
    assert max(r["goals"] or 0 for r in rows)==1.9


def test_missing_value_releases_independently_verified_final_market():
    s=snapshot()
    assert not desk.opportunities(s,et(6,44),{}, {})
    assert desk.opportunities(s,et(6,45),{}, {})==[("final",et(6,45),et(7,30))]
    assert not desk.opportunities(s,et(7,30),{}, {})


def test_partial_value_cannot_shorten_transport_gap():
    s=snapshot()
    slots=desk.opportunities(s,et(6,50),{}, {"last_platform_at":et(6,44).isoformat()})
    assert slots==[("final",et(7,29),et(7,30))]
