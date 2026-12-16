from datetime import datetime, timezone
from vortex.fpl import FplSnapshot
from vortex.thu_goalkeepers import build


def test_keepers_doubles_blanks_and_selection():
    teams={i:{"name":f"Club {i}","short_name":f"C{i}","code":i} for i in range(1,7)}
    events=[{"id":w,"is_next":w==12} for w in range(12,20)]
    players=[dict(team=i,id=i,code=i,status="i" if i==1 else "a",element_type=1,web_name=f"K{i}",
                  starts=10,minutes=900,now_cost=45,saves=21,clean_sheets=3) for i in teams]
    players.extend([dict(players[0],id=101,status="a",starts=2),dict(players[1],element_type=2,id=102,starts=20)])
    fixtures=[dict(event=w,team_h=i,team_a=7-i,team_h_difficulty=i,team_a_difficulty=3)
              for w in (12,12,14,15,16,17,18,19) for i in (1,2,3)]
    s=FplSnapshot(players,teams,events,fixtures,datetime.now(timezone.utc))
    b=build(s,None)
    f=b["facts"]
    assert f["weeks"]==list(range(12,19))
    assert len(f["rows"])==4 and len({r["club"] for r in f["rows"]})==4
    assert f["rows"][0]["name"]=="K2" and all(r["name"]!="K1" for r in f["rows"])
    assert len(f["rows"][0]["weeks"][0])==2 and not f["rows"][0]["weeks"][1]
    assert f==build(s,"other date")["facts"]
