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
    assert not desk.publishing_hours(uk(8,month=2,day=3))


def root_and_get():
    clubs=["Man Utd","Spurs"]+sorted(desk.EXPECTED_CLUBS-{"man utd","tottenham hotspur"})
    root={"title":"Winter 2027 Transfer Centre","items":[{"response":{"type":"playlist","id":i}}
           for i in range(20)]}
    def get(url, *, params=None):
        if url in desk.TRACKERS:
            return SimpleNamespace(text='<section data-playlist-id="12345">')
        n=int(url.split("/")[-1])
        if n==12345:
            return SimpleNamespace(json=lambda: root)
        rows=[]
        stamp=int(uk(11).timestamp()*1000)
        if n in (0,1):
            rows=[{"response":{"title":"One Player", "description":"- "+ ("Tottenham" if n==0 else "Man United"),
                   "publishFrom":stamp,"tags":[{"label":"loan-out" if n==0 else "loan-in"}],
                   "links":[{"promoUrl":"https://www.manutd.com/en/news/loan?utm_campaign=tracking"}]}},
                  {"response":{"title":"Do Not Post","description":"- Anywhere","publishFrom":stamp,
                   "tags":[{"label":"player-released"}]}}]
        return SimpleNamespace(json=lambda:{"title":"Winter 2027 - Transfer Centre - "+clubs[n],
               "references":[{"type":"SDP_FOOTBALL_TEAM","sid":str(n+1)}],"items":rows})
    return root,get


def test_official_playlist_and_directional_dedup():
    root,get=root_and_get()
    source,url=desk.find_winter(get)
    assert source is root
    rows=desk.records(root,url,uk(10),uk(12),get)
    assert len(rows)==1
    item=next(iter(rows.values()))
    assert (item["from"],desk.club(item["to"]),item["kind"])==("Man Utd","tottenham hotspur","Loan")
    assert item["source"]=="https://www.manutd.com/en/news/loan"
    with pytest.raises(ValueError,match="20 clubs"):
        desk.records({"items":root["items"][:-1]},url,uk(10),uk(12),get)
    root["title"]="Summer 2026 Transfer Centre"
    with pytest.raises(ValueError,match="not published"):
        desk.find_winter(get)


def test_enrichment_does_not_turn_value_or_rumours_into_fees():
    row={"name":"One Player","kind":"Confirmed transfer","fee":"Not disclosed","term":"Not disclosed",
         "source":"https://www.arsenal.com/news/new-signing"}
    hay='<article><p>One Player reportedly signs for £50m.</p><p>The market value of One Player is £18m.</p><p>One Player signs on a permanent four-year contract for an initial £12 million.</p></article>'
    good=desk.enrich(row,lambda _:SimpleNamespace(text=hay))
    assert (good["kind"],good["fee"],good["term"])==("Permanent","Initial £12 million","four-year")
    bad=desk.source_link({"links":[{"promoUrl":"https://arsenal.com.invalid/move"}]},"official")
    assert bad=="official"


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
    monkeypatch.setattr(desk,"enrich",lambda r:r)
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
    assert "2 confirmed" in sent[0].caption and sent[0].caption.count("#")==4
    assert tick(first+timedelta(hours=1)) is None
    assert len(sent)==1
