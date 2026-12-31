from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from vortex import sun_suspension_watch as m

NOW=datetime(2026,12,7,12,tzinfo=timezone.utc)
DOC="""<time datetime="06 Dec 2026"></time><table><tr><th>Player</th><th>Club</th><th>Pos.</th><th>Suspended for</th></tr>
<tr><th>José Perez</th><td>ARS</td><td>MID</td><td>GW15</td></tr></table>
<table><tr><th>Player</th><th>Club</th><th>Pos.</th><th>Yellow cards</th></tr>
<tr><th>Mark Doe</th><td>ARS</td><td>DEF</td><td>4</td></tr></table>"""


def snapshot():
    a=dict(id=1,web_name="Perez",first_name="José",second_name="Perez",team=1,status="s")
    b=dict(id=2,web_name="Doe",first_name="Mark",second_name="Doe",team=1,status="a",yellow_cards=4)
    return SimpleNamespace(gameweek=lambda:15,players=[a,b],team=lambda p:"ARS",
        fixtures=[dict(finished=True,team_h=1,team_a=2)]*14,
        fixtures_for_gameweek=lambda p,g:[("LIV","H",4,14)],
        team_code=lambda p:3,photo_code=lambda p:p["id"])


def test_two_distinct_lists(monkeypatch):
    monkeypatch.setattr(m,"_bulletin",lambda now:m._parse(DOC,now))
    b=m.build(snapshot(),NOW)
    assert [r["id"] for r in b["facts"]["banned"]]==[1]
    assert [r["id"] for r in b["facts"]["watch"]]==[2]
    assert b["facts"]["banned"][0]["fixture"]=="LIV (H)"
    assert len([w for w in b["caption"].split() if w.startswith("#")])==3


def test_hold_when_next_week_not_confirmed(monkeypatch):
    monkeypatch.setattr(m,"_bulletin",lambda now:m._parse(DOC.replace("GW15","GW14"),now))
    with pytest.raises(ValueError,match="No verified"):
        m.build(snapshot(),NOW)


def test_mutually_exclusive_statuses(monkeypatch):
    monkeypatch.setattr(m,"_bulletin",lambda now:m._parse(DOC,now))
    s=snapshot(); s.players[0]["status"]="i"
    with pytest.raises(ValueError,match="mismatch"): m.build(s,NOW)
    s=snapshot(); s.players[1]["status"]="i"
    assert not m.build(s,NOW)["facts"]["watch"]
    s=snapshot(); s.fixtures*=2
    assert not m.build(s,NOW)["facts"]["watch"]


def test_scope_and_freshness():
    assert m._weeks("GW15–GW17")=={15,16,17}
    assert m._weeks("GW15 & GW17")=={15,17}
    with pytest.raises(ValueError): m._weeks("FA Cup GW15")
    with pytest.raises(ValueError,match="stale"): m._parse(DOC.replace("06 Dec","06 Nov"),NOW)
    with pytest.raises(ValueError): m._parse(DOC.replace("Suspended for","Cup matches"),NOW)


def test_short_bulletin_name_requires_unique_club_match():
    s = snapshot()
    player = dict(first_name="Bruno Miguel", second_name="Borges Fernandes",
                  web_name="B.Fernandes")
    s.players = [player]
    s.team = lambda p: "MUN"
    row = ("Bruno Fernandes", "MUN")
    assert m._player(s, row) is player
    s.players.append(dict(player))
    with pytest.raises(ValueError, match="uniquely"):
        m._player(s, row)


def test_unknown_watch_entry_preserves_verified_rows(monkeypatch):
    doc = DOC.replace("<tr><th>Mark Doe", "<tr><th>Unknown</th><td>ARS</td><td>MID</td><td>4</td></tr><tr><th>Mark Doe")
    monkeypatch.setattr(m, "_bulletin", lambda now: m._parse(doc, now))
    facts = m.build(snapshot(), NOW)["facts"]
    assert [p["id"] for p in facts["banned"]] == [1]
    assert [p["id"] for p in facts["watch"]] == [2]
    doc = doc.replace("José Perez", "Unknown")
    with pytest.raises(ValueError, match="uniquely"):
        m.build(snapshot(), NOW)
