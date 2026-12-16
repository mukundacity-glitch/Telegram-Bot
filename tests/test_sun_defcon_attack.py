from datetime import datetime, timezone
from types import SimpleNamespace
import pytest
from vortex.sun_defcon_attack import build

def sample():
    players=[dict(id=i,element_type=2,minutes=450,defensive_contribution=20*i,expected_goals="1",expected_assists="0.5",total_points=i,web_name=f"Player {i}") for i in range(1,27)]
    return SimpleNamespace(players=players,gameweek=lambda:15,team_code=lambda p:1,photo_code=lambda p:p["id"],team=lambda p:"ARS")

def test_per90_sample_and_denominators():
    s=sample(); s.players[-1]["minutes"]=299
    b=build(s,datetime.now(timezone.utc)); rows=b["facts"]["rows"]
    assert len(rows)==24 and rows[0]["id"]==25
    assert rows[0]["dc90"]==100 and rows[0]["xgi90"]==pytest.approx(.3)
    assert sum(w.startswith("#") for w in b["caption"].split() if w!="30/32")==3

def test_does_not_use_awarded_points_for_missing_actions():
    s=sample();p=s.players[-1];del p["defensive_contribution"];p["defcon_points"]=2
    with pytest.raises(ValueError,match="defensive_contribution"): build(s,datetime.now(timezone.utc))
