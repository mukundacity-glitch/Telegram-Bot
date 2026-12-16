from datetime import datetime, timezone, timedelta
import re

import pytest
from PIL import Image

from vortex.fpl import FplSnapshot
from vortex.fri_keeper_spotlight import KEY, compare, build, render
from vortex.schedule import weekly_board_due, legacy_slots
from vortex.wednesday_delivery import publish

AT = datetime(2026, 12, 12, 2, tzinfo=timezone.utc)


def sample():
    records = [(900, 43, 27), (810, 27, 9), (450, 10, 9), (540, 14, 7),
               (720, 17, 15), (449, 80, 2), (900, 29, 14)]
    players = [dict(id=i+1, element_type=1, code=i+10, team=i+1, web_name=f"Keeper {i+1}",
                    minutes=m, saves=s, goals_conceded=c, now_cost=50)
               for i,(m,s,c) in enumerate(records)]
    teams = {p["team"]: {"short_name": f"T{p['id']}", "code":p["team"]} for p in players}
    return FplSnapshot(players,teams,[{"id":15,"deadline_time":"2026-12-12T13:30:00Z"}],[],AT)


def test_rates_medians_and_sample_floor():
    data = sample()
    r = compare(data)
    assert r["n"] == 6 and r["leaders"][0]["sv90"] == 4.3
    assert r["leaders"][1]["gc90"] == 1
    assert r["medians"]["sv90"] == pytest.approx(2.6166666667)
    assert not any(x["id"] == 6 for x in r["rows"])
    cap = build(data,AT)["caption"]
    assert cap.startswith("27/32") and re.findall(r"#[A-Za-z]+",cap) == [
        "#FPL", "#FPLCommunity", "#FPLVortex"]


def test_ties_and_invalid_stats():
    data = sample()
    data.players[1].update(minutes=540,saves=18,goals_conceded=6)
    data.players[3].update(goals_conceded=6)
    assert compare(data)["leaders"][1]["tied"]
    data.players[1].pop("saves")
    with pytest.raises(ValueError,match="statistics"):
        compare(data)


@pytest.mark.parametrize("at",[AT, datetime(2026,7,11,1,tzinfo=timezone.utc)])
def test_friday_nine_eastern(monkeypatch, at):
    monkeypatch.setenv("FPL_FRIDAY_REFRESHED","true")
    assert legacy_slots(at)[KEY] == (21,0)
    assert weekly_board_due(KEY,at)
    assert not weekly_board_due(KEY,at-timedelta(minutes=1))
    assert not weekly_board_due(KEY,at+timedelta(days=1))


def test_dual_delivery_receives_native_board(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_FRIDAY_REFRESHED","true")
    monkeypatch.setattr("vortex.fri_keeper_spotlight._asset",
                        lambda k:(k, Image.new("RGBA",(80,80),"steelblue")))
    delivered = []
    def receipt(post, *args, **kwargs):
        delivered.append(post)
        return {"delivered":True,"discord_delivered":True}
    monkeypatch.setattr("vortex.wednesday_delivery.publish_shared",receipt)
    assert publish(KEY, sample(), AT, journal=tmp_path/"journal.json",assets=tmp_path,
                   telegram=object(),discord=object(),clock=lambda:AT,build=build,render=render)==0
    assert len(delivered)==1 and delivered[0].telegram_document
    with Image.open(delivered[0].image) as im:
        assert (im.size,im.info["vortex_graphic_number"]) == ((7680,4320),"27/32")
