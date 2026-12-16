from datetime import timedelta

from PIL import Image
import pytest

from test_autonomous_engine import world
from vortex import wed_most_sold as sold
from vortex.queue_retry import verified_caption


def test_position_ranking_and_verdict(world):
    snapshot, now, *_ = world
    for p in snapshot.players:
        p["status"]="a"
    top = max(snapshot.players,key=lambda p:p["transfers_out_event"])
    top.update(status="s",chance_of_playing_next_round=0)
    board=sold.build(snapshot,now)
    assert board==sold.build(snapshot,now+timedelta(seconds=20))
    verified_caption(board["title"],board["caption"])
    rows=board["facts"]["rows"]
    assert [sum(r["pos"]==p for r in rows) for p in range(1,5)]==[2,5,5,3]
    for p in range(1,5):
        outs=[r["out_count"] for r in rows if r["pos"]==p]
        assert outs==sorted(outs,reverse=True)
    assert [r["id"] for r in rows if r["verdict"]=="SELL"]==[top["id"]]
    assert all(len(r["fixtures"])==5 for r in rows)
    top["code"]=None
    with pytest.raises(ValueError,match="ranked player"):
        sold.build(snapshot,now)


def test_native_single_image(world, tmp_path, monkeypatch):
    snapshot,now,*_=world
    for p in snapshot.players:
        p["status"]="a"
    monkeypatch.setattr(sold,"_asset",lambda k:(k,Image.new("RGBA",(50,50),"blue")))
    result=sold.render(sold.build(snapshot,now),snapshot,tmp_path/"proof.png")
    assert result.stat().st_size<=8_000_000
    with Image.open(result) as img:
        assert img.size==(7680,4320) and img.info["vortex_graphic_number"]=="16/32"
