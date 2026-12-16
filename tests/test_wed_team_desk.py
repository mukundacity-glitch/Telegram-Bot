from datetime import timedelta
import json
import pytest
from test_extra_posts import sample
from vortex.wed_team_desk import build


def inputs():
    snap=sample()
    for i,p in enumerate(snap.players):
        p.update(element_type=2+(i//20)%3, minutes=700, form="4.2", selected_by_percent="3.5", status="a")
    return snap


def test_verified_history_positional_options_and_stable_facts():
    snap=inputs()
    board=build(snap,snap.fetched_at)
    f=board["facts"]
    assert json.loads(json.dumps(f))==f and f["gameweek"]==7
    assert build(snap,snap.fetched_at+timedelta(minutes=1))["facts"]==f
    assert [p["position"] for p in f["players"]]==["DEF","MID","FWD"]
    assert len(f["history"])==1
    assert set(f["history"][0])=={"opponent","venue","gf","ga"}


def test_reject_missing_positional_option():
    snap=inputs()
    for p in snap.players:
        p["element_type"]=3
    with pytest.raises(ValueError,match="DEF"):
        build(snap,snap.fetched_at)
