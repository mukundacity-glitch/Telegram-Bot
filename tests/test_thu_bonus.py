from datetime import datetime,timezone
from unittest.mock import patch
from vortex.fpl import FplSnapshot
from vortex import thu_bonus


def sample():
    ps=[dict(id=i,element_type=2,team=1,code=i,web_name=f"P{i}",now_cost=45) for i in range(1,12)]
    return FplSnapshot(ps,{1:{"code":3,"short_name":"ARS"}},
                       [dict(id=i,finished=i<=11) for i in range(1,13)],
                       [dict(event=i,finished=i<=11) for i in range(1,13)],datetime.now(timezone.utc))


def test_awarded_season_totals_not_last_ten_and_tiebreak():
    def stats(session,url):
        gw=int(url.split("/")[-3])
        return {i:(0 if gw==11 else 15 if i==11 else 90,
                   3 if gw==1 else (1 if gw==10 else 0),i) for i in range(1,12)}
    with patch("vortex.saturday_boards._round_stats",stats):
        board=thu_bonus.build(sample(),None)
    facts=board["facts"]
    assert facts["weeks"]==list(range(2,12))
    assert [r["id"] for r in facts["rows"]]==list(range(10,0,-1))
    assert facts["rows"][0]["timeline"]==[0]*8+[1,None]
    assert facts["rows"][0]["total"]==4
    assert board["caption"].startswith("19/32")
