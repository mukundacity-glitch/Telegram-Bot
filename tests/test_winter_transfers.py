from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from vortex import winter_transfers as desk


def uk(hour, minute=0, *, month=1, day=10):
    return datetime(2027,month,day,hour,minute,tzinfo=desk.UK)


def test_monitor_and_publish_windows_keep_quiet_hour():
    assert not desk.publishing_hours(uk(7,59))
    assert desk.publishing_hours(uk(8))
    assert not desk.publishing_hours(uk(9,15))  # 04:15 Eastern in January
    assert desk.publishing_hours(uk(10))
    assert desk.publishing_hours(uk(18,59))
    assert not desk.publishing_hours(uk(19))
    assert desk.publishing_hours(uk(8,month=2,day=2))
    assert desk.publishing_hours(uk(8,month=2,day=3))
    assert desk.publishing_hours(uk(14,month=7,day=15))
    assert desk.polling_interval(uk(14,month=7,day=15)) == timedelta(minutes=12)
    assert desk.polling_interval(uk(14,month=3,day=15)) == timedelta(minutes=55)


def confirmed_payload():
    stamp=uk(11).isoformat()
    one={"name":"Bea Player","transferDate":stamp,
         "playerId":25,"fromClubId":302,"toClubId":2,"fromClubFullName":"Away Club",
         "toClubFullName":"Premier Club",
         "transferType":{"localizationKey":"contract"},
         "fee":{"localizedFeeText":"transfer_fee","value":5000000},
         "toDate":"2029-06-30T00:00:00Z"}
    rows=[
        one,one,
        {**one,"playerId":26,"fee":{"localizedFeeText":"transfer_type_free_transfer"}},
        {**one,"playerId":27,"transferType":{"localizationKey":"on_loan"},
         "fee":{"localizedFeeText":"on_loan"},"marketValue":4000000},
        {**one,"playerId":28,"isRumor":True},
        {**one,"playerId":29,"fromClubId":302,"toClubId":303},
        {**one,"playerId":30,"contractExtension":True},
        {**one,"playerId":31,"amountEuroEstimated":4000000},
    ]
    return {"details":{"id":47,"selectedSeason":"2026/2027"},
            "transfers":{"type":"league","data":rows},
            "table":[{"data":{"leagueId":47,"table":{"all":[{"id":x} for x in range(1,21)]}}}]}


def test_fotmob_confirmed_only_without_other_sources():
    p=confirmed_payload()
    out=desk.fotmob_rows(p,uk(10),uk(12))
    assert [(r["kind"],r["fee"]) for r in out.values()] == [
        ("Permanent","€5,000,000"),("Free transfer","Free transfer"),
        ("Loan","Not disclosed"),("Permanent","Not disclosed"),
    ]
    assert all(r["term"]=="Through Jun 2029" for r in out.values())
    assert not desk.fotmob_rows(p,uk(11,1),uk(12))
    with pytest.raises(ValueError,match="membership"):
        desk.fotmob_rows({**p,"table":[]},uk(10),uk(12))


def test_parser_only_accepts_fotmob_premier_league_page():
    import json
    props={"props":{"pageProps":confirmed_payload()}}
    html='<script id="__NEXT_DATA__" type="application/json" crossorigin="anonymous">'+json.dumps(props)+'</script>'
    assert desk.fotmob_payload(html)==confirmed_payload()
    props["props"]["pageProps"]["details"]["id"]=118
    with pytest.raises(ValueError,match="Premier League"):
        desk.fotmob_payload('<script id="__NEXT_DATA__">'+json.dumps(props)+'</script>')


def test_staggers_regular_queue_and_never_replays(monkeypatch,tmp_path):
    row={"name":"A. Player","from":"Arsenal","to":"Everton","kind":"Loan","fee":"Not disclosed",
         "term":"Not disclosed","source":"https://www.premierleague.com/en/transfers",
         "published":uk(11).isoformat()}
    first=uk(11,10)
    source=lambda:({},row["source"])
    def load(_,url,since,now):
        return {"one":row, "two":{**row,"name":"B. Player"}} if now>=first+timedelta(minutes=12) else {"one":row}
    data=SimpleNamespace(gameweek=lambda:20)
    monkeypatch.setattr(desk,"safe_gap",lambda *a:True)
    sent=[]
    def render(rows,p,snapshot):
        p.write_bytes(b"mock-png")
        assert len(rows)==2
        return p
    def send(post,path,*args,**kwargs):
        sent.append(post)
        entry={"delivered":True,"discord_delivered":True}
        desk.save_journal(path,{post.identity:entry})
        return entry
    monkeypatch.setattr("vortex.winter_transfer_graphic.render",render)
    monkeypatch.setattr(desk,"publish_shared",send)
    def tick(at):
        return desk.tick(data,at,tmp_path,object,object,source=source,load_rows=load)
    assert tick(first) is None
    out=tick(first+timedelta(minutes=13))
    assert out["new_posts"]==1 and out["status"]=="transfer-desk"
    assert "2 confirmed" in sent[0].caption and sent[0].caption.count("#")==3
    assert tick(first+timedelta(hours=1)) is None
    assert len(sent)==1
