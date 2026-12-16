from datetime import datetime, timezone
from vortex.fpl import FplSnapshot
from vortex.wed_fixture_guide import PALETTE, build


def test_guide_live_horizon_doubles_blanks_sort_and_verdicts():
    teams = {i: {"name": f"Club {i}", "short_name": f"C{i}", "code": 100+i} for i in range(1,7)}
    events = [{"id": w, "is_next": w==10} for w in range(10,17)]
    players = [{"team": i, "id": i, "code": i, "status": "i" if i==6 else "a",
                "web_name": f"Player {i}", "element_type": 2, "form": "4.2", "minutes": 900,
                "chance_of_playing_next_round": 0 if i==6 else 100, "total_points": 35} for i in teams]
    fixtures = [{"event": w, "team_h": i, "team_a": 7-i, "team_h_difficulty": i,
                 "team_a_difficulty": min(6-i,5)} for w in [10,10,12,13,14,15,16] for i in [1,2,3]]
    s = FplSnapshot(players,teams,events,fixtures,datetime.now(timezone.utc))
    b = build(s,None)
    f = b["facts"]
    assert f["weeks"] == list(range(10,16))
    assert len(f["easy"]) == len(f["tough"]) == 3
    assert len({r["crest"] for r in f["easy"]+f["tough"]}) == 6
    best,worst = f["easy"][0],f["tough"][0]
    assert best["name"]=="Club 1" and best["verdict"]=="BUY"
    assert worst["name"]=="Club 6" and worst["verdict"]=="SELL"
    assert f["tough"][1]["verdict"]=="HOLD"
    assert len(best["weeks"][0])==2 and best["weeks"][1]==[] and best["count"]==6
    assert PALETTE["SELL"][1]=="#FFFFFF" and PALETTE["BUY"][1]==PALETTE["HOLD"][1]=="#111111"
    assert f == build(s,"later")["facts"]
