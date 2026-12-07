from collections import Counter
from datetime import datetime, timedelta
from PIL import Image
import pytest

from vortex import weekly_stats, weekly_stats_delivery
from vortex.fpl import FplSnapshot
from vortex.schedule import TIMEZONE
from vortex.syndication import DeliveryRejected

SUNDAY = datetime(2026, 12, 13, 8, tzinfo=TIMEZONE)


def sample(gw, day, offset=0):
    ids = range(offset + 1, offset + 121)
    players = [dict(id=pid, code=1000+pid, web_name=f'Player {pid}', team=1,
                    element_type=1 if pid % 7 == 0 else 2 if pid % 2 else 3,
                    selected_by_percent='2.4') for pid in ids]
    events = [dict(id=gw, finished=True, data_checked=True)]
    fixtures = [dict(id=gw*10, event=gw, finished=True, started=True,
                     kickoff_time=(day-timedelta(days=1)).isoformat(), team_h=1, team_a=2)]
    snapshot = FplSnapshot(players,{1:dict(name='One', code=10)},events,fixtures,day)
    rows = [dict(id=pid, explain=[dict(fixture=gw*10)],
                 stats=dict(minutes=90, goals_scored=1+pid%4, assists=1+pid%3,
                            expected_goals='1.28', expected_assists='1.19',
                            clean_sheets=1, saves=3+pid%6, defensive_contribution=11+pid%7,
                            total_points=7+pid%9, bonus=2+pid%2)) for pid in ids]
    return snapshot, {"elements":rows}


def test_weekly_metric_families_and_material_novelty():
    earlier = SUNDAY-timedelta(days=7)
    snapshot, live = sample(14,earlier)
    first, proof = weekly_stats.build(snapshot,earlier,14,live,[])
    next_snapshot, next_live = sample(15,SUNDAY)
    second, second_proof = weekly_stats.build(next_snapshot,SUNDAY,15,next_live,[proof])
    assert first.gw == 14 and second.gw == 15
    assert Counter(f["family"] for f in second_proof["facts"]) == {"Attack":4,"Defence":3,"FPL returns":3}
    assert len({f["code"] for f in second_proof["facts"]}) == 10
    assert len({f["code"] for f in second_proof["facts"]}-{f["code"] for f in proof["facts"]}) >= 7
    assert not ({(f["code"],f["metric"]) for f in proof["facts"]}
                & {(f["code"],f["metric"]) for f in second_proof["facts"]})
    assert 'GW15 FINAL' in second.kicker and 'officially settled GW15' in second.caption
    assert len(second.caption) <= 1024


def test_missing_settlement_stale_round_and_insufficient_evidence_fail_closed():
    snapshot, live = sample(15,SUNDAY)
    snapshot.events[0]["data_checked"] = False
    with pytest.raises(ValueError,match="officially settled"):
        weekly_stats.build(snapshot,SUNDAY,15,live,[])
    snapshot.events[0]["data_checked"] = True
    with pytest.raises(ValueError,match="officially settled"):
        weekly_stats.build(snapshot,SUNDAY+timedelta(days=8),15,live,[])
    for row in live["elements"]:
        row["stats"]["saves"]=0
    with pytest.raises(ValueError,match="ten materially new"):
        weekly_stats.build(snapshot,SUNDAY,15,live,[])
    snapshot, live = sample(15,SUNDAY)
    _, prior = weekly_stats.build(snapshot,SUNDAY,15,live,[])
    with pytest.raises(ValueError,match="already covered"):
        weekly_stats.build(snapshot,SUNDAY,15,live,[prior])
    live["elements"][0]["explain"] = [{"fixture":999}]
    with pytest.raises(ValueError,match="unverified fixtures"):
        weekly_stats.build(snapshot,SUNDAY,15,live,[])


def test_verified_weekly_board_renders_local_numbered_image(tmp_path,monkeypatch):
    snapshot, live = sample(15,SUNDAY)
    monkeypatch.setattr(weekly_stats,"fetch_round",lambda _:live)
    monkeypatch.setattr("vortex.daily_stats_render._media",lambda *_:None)
    monkeypatch.setattr("vortex.daily_stats_render._player_image",lambda *_:None)
    result=weekly_stats_delivery.publish(snapshot=snapshot,now=SUNDAY,key="2026-12-13:daily_stats",
             journal=tmp_path/"journal.json",manifest=tmp_path/"manifest.json",assets=tmp_path,
             telegram=None,discord=None,preview=True)
    assert result == 0 and not (tmp_path/"manifest.json").exists()
    from vortex.graphic_numbers import graphic_label
    with Image.open(tmp_path/"2026-12-13-weekly-stats-preview.png") as image:
        assert image.size == (1920,1080) and image.info["vortex_graphic_number"] == graphic_label("daily_stats")


def test_successful_channel_is_not_resent_and_changed_image_is_rejected(tmp_path,monkeypatch):
    snapshot, live = sample(15,SUNDAY)
    calls = []
    def fetch(gw):
        calls.append(("fetch",gw))
        return live
    monkeypatch.setattr(weekly_stats,"fetch_round",fetch)
    monkeypatch.setattr(weekly_stats_delivery,"render_daily_stats",
                        lambda article,path,_session:Image.new("RGB",(1920,1080)).save(path))
    class Telegram:
        def send_png(self, path, caption, title, gw):
            calls.append(("telegram",path.read_bytes(),caption))
            return 127
    class Discord:
        def send(self,post):
            assert post.identity == "2026-12-13:daily_stats"
            calls.append(("discord",post.image.read_bytes(),post.caption))
            if sum(row[0]=="discord" for row in calls) == 1:
                raise DeliveryRejected()
            return "456"
    def deliver():
        return weekly_stats_delivery.publish(snapshot=snapshot,now=SUNDAY,key="2026-12-13:daily_stats",
                journal=tmp_path/"journal.json",manifest=tmp_path/"manifest.json",assets=tmp_path,
                telegram=Telegram(),discord=Discord())
    with pytest.raises(RuntimeError,match="Partial delivery"):
        deliver()
    from vortex.syndication import load_journal, save_journal
    manifest = tmp_path/"manifest.json"
    evidence = load_journal(manifest)
    key = "2026-12-13:daily_stats"
    original = evidence[key]["caption"]
    evidence[key]["caption"] += "changed"
    save_journal(manifest, evidence)
    with pytest.raises(ValueError,match="caption changed"):
        deliver()
    evidence[key]["caption"] = original
    save_journal(manifest, evidence)
    assert deliver() == 0
    assert [row[0] for row in calls] == ["fetch","telegram","discord","discord"]
    assert len({row[1:] for row in calls[1:]}) == 1
    (tmp_path/"2026-12-13-weekly-stats.png").write_bytes(b"changed")
    with pytest.raises(OSError):
        deliver()
    assert len(calls) == 4
