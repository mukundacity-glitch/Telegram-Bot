from datetime import datetime,timedelta
from types import SimpleNamespace

import pytest

from vortex import schedule
from vortex.fri_season_against import compute
from vortex.graphic_numbers import updated_label


def sample():
    f={"id":41,"event":1,"finished":True,"team_h":1,"team_a":2,"team_h_score":1,"team_a_score":2,
       "kickoff_time":"2026-09-01T18:00:00Z",
       "stats":[{"identifier":"bps","h":[{"element":i} for i in range(1,11)],
                                  "a":[{"element":i} for i in range(12,23)]}]}
    s=SimpleNamespace(teams={1:{"name":"A","code":1},2:{"name":"B","code":2}},fixtures=[f])
    els=[]
    for i in range(1,23):
        dc=2 if i in (11,13) else 0
        base=-1 if i==12 else 2
        els.append({"id":i,"stats":{"total_points":base+dc},"explain":[
            {"fixture":41,"stats":[{"identifier":"minutes","value":90,"points":base},
                                   {"identifier":"defensive_contribution","value":21 if dc else 0,"points":dc}]}]})
    history={"history":[{"fixture":41,"opponent_team":2,"was_home":True}]}
    return s,{1:{"elements":els}},history


def test_both_tables_reconcile_with_negatives_and_historical_fixture_membership():
    s,events,history=sample()
    requested=[]
    def load(i):
        requested.append(i)
        return history
    left,right=compute(s,1,events,load)
    assert requested==[11]
    assert left==dict(name="A",crest=1,dc=1,points=21,played=1,form=["L"])
    assert right==dict(name="B",crest=2,dc=1,points=24,played=1,form=["W"])


def test_missing_or_unreconciled_records_never_publish_partial_totals():
    s,events,history=sample()
    with pytest.raises(ValueError,match="Historical opponent"):
        compute(s,1,events,lambda _:{"history":[{"fixture":41,"was_home":True,"opponent_team":1}]})
    events[1]["elements"][0]["stats"]["total_points"]=3
    with pytest.raises(ValueError,match="totals"):
        compute(s,1,events,lambda _:history)


def test_only_friday_eight_am_uses_this_new_series_number(monkeypatch):
    at=datetime(2026,12,11,8,tzinfo=schedule.TIMEZONE)
    monkeypatch.setenv("FPL_FRIDAY_REFRESHED","true")
    assert schedule.legacy_slots(at)=={"fri-season-against":(8,0),"fri-fh-spotlight":(11,0),"fri-fixture-run":(17,0),"fri-keeper-spotlight":(21,0)}
    assert schedule.resolve_slot("auto","0 8 * * 5",at)=="fri-season-against"
    assert updated_label("fri-season-against")=="23/32"
    with pytest.raises(ValueError,match="not active"):
        schedule.resolve_slot("auto","0 8 * * 5",at+timedelta(days=1))
