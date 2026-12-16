from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from vortex.official_news_alerts import candidates, copy_for, safe_slot, TAGS

NOW = datetime(2026,12,9,2,tzinfo=timezone.utc)  # 21:00 ET
REPORT = {"status":"no-new-verified-content","queue_enumerated":True,
          "next_due":{"trigger":(NOW+timedelta(hours=2)).isoformat()}}


def player(**changes):
    return {"id":11,"team":1,"web_name":"Example","status":"i",
            "news_added":(NOW-timedelta(minutes=10)).isoformat(),
            "news":"Injured",**changes}


def snapshot(*players):
    return SimpleNamespace(players=players,teams={1:{"name":"Arsenal"}},
                           gameweek=lambda:15,fetched_at=NOW)


def test_copy_exact_tags_and_limit():
    caption=copy_for("Example","Arsenal","i",15)
    assert len(caption)<=280 and caption.count("#")==3
    assert caption.endswith(TAGS) and "https://fantasy.premierleague.com/" in caption


def test_fresh_official_only_and_duplicate():
    snap=snapshot(player(),player(id=12,news_added=(NOW-timedelta(days=1)).isoformat()),
                  player(id=13,news_added=(NOW+timedelta(hours=1)).isoformat()),
                  player(id=14,status="a",news=""),player(id=15,web_name="https://spam"))
    rows=candidates(snap,NOW,{})
    assert len(rows)==1
    assert not candidates(snap,NOW,{rows[0][1]:{"delivered":True}})
    assert not candidates(snap,NOW+timedelta(hours=1),{})


def test_priority_and_cooldown_fail_closed():
    deadline=NOW+timedelta(days=2)
    assert safe_slot(REPORT,NOW,deadline,None)
    for changed in ({"posts_due":1},{"new_posts":1},{"source_error":"failed"},
                    {"posts_retry_pending":1},{"next_due":None},
                    {"next_due":{"trigger":(NOW+timedelta(minutes=44)).isoformat()}}):
        assert not safe_slot({**REPORT,**changed},NOW,deadline,None)
    assert not safe_slot(REPORT,NOW,deadline,NOW+timedelta(minutes=1))
    assert not safe_slot(REPORT,NOW,deadline=None,cooldown=None)
    assert not safe_slot(REPORT,NOW,NOW+timedelta(hours=2),None)
    assert not safe_slot(REPORT,NOW-timedelta(hours=4),deadline,None)
