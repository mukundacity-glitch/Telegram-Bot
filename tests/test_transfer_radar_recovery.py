from datetime import date, datetime, timedelta

import pytest

from vortex.friday_decisions import RADAR, build_for, render
from vortex.fixture_schedule import GAP, eastern_at, plan_cycle
from vortex.fpl import FplSnapshot

START = date(2026, 12, 15)
NOW = eastern_at(date(2026, 12, 18), 12)


def snapshot(deadline=None):
    deadline = deadline or NOW + timedelta(days=1)
    events = [dict(id=w, is_next=w==16, deadline_time=(deadline+timedelta(weeks=w-16)).isoformat())
              for w in range(16,19)]
    fixtures = [dict(id=w, event=w, team_h=1, team_a=2, team_h_difficulty=2,
                     team_a_difficulty=4, kickoff_time=(deadline+timedelta(weeks=w-16,hours=2)).isoformat())
                for w in range(16,19)]
    players = [dict(id=i, team=1, web_name=f"Player {i}", minutes=720, status="a",
                    element_type=(i-1)%4+1, now_cost=50, transfers_in_event=i*100)
               for i in range(1,9)]
    return FplSnapshot(players,{1:dict(short_name="AAA"),2:dict(short_name="BBB")},events,fixtures,NOW)


def model(snap, now, gw):
    return {(p["id"],gw):dict(gw=gw,xpts=12-p["id"]) for p in snap.players}


def test_forecast_first_and_does_not_require_official_ep_next():
    board = build_for(RADAR,snapshot(),NOW,forecast_loader=model)
    assert board["facts"]["method"] == "verified-forecast"
    assert [r["id"] for r in board["facts"]["rows"]] == [1,2,3,4]


@pytest.mark.parametrize("partial",[False,True])
def test_no_forecast_or_partial_forecast_uses_one_official_method(partial):
    def loader(snap,now,gw):
        return {(1,gw):dict(gw=gw,xpts=10)} if partial else {}
    board = build_for(RADAR,snapshot(),NOW,forecast_loader=loader)
    assert board["facts"]["method"] == "official-transfer-trends"
    assert [r["id"] for r in board["facts"]["rows"]] == [5,6,7,8]
    assert all(r["points"] is None for r in board["facts"]["rows"])
    assert "Popularity, not an xPts forecast" in board["caption"]


def test_fallback_render_and_stale_snapshot(tmp_path):
    snap = snapshot()
    board = build_for(RADAR,snap,NOW,forecast_loader=lambda *_:{})
    from PIL import Image
    with Image.open(render(board,snap,tmp_path/"radar.png")) as im:
        assert im.size == (7680,4320)
        assert im.info["vortex_graphic_number"] == "25/32"
    with pytest.raises(ValueError,match="Refresh official transfer counts"):
        build_for(RADAR,snap,NOW+timedelta(minutes=21),forecast_loader=lambda *_:{})


def test_radar_respects_early_deadline_and_spacing():
    deadline = eastern_at(date(2026,12,18),9)
    snap = snapshot(deadline)
    plan = plan_cycle(snap.events,snap.fixtures,START)
    item = next(i for i in plan["items"] if i["number"] == 25)
    assert item["status"] == "planned"
    assert datetime.fromisoformat(item["at"]) < deadline-timedelta(minutes=95)
    times = sorted(datetime.fromisoformat(i["at"]) for i in plan["items"] if i["at"])
    assert all(b-a >= GAP for a,b in zip(times,times[1:]))


def test_deadline_rollover_does_not_pin_radar_to_expired_round():
    snap = snapshot()
    snap.events[0]["is_next"] = False
    snap.events[1]["is_next"] = True
    as_of = NOW + timedelta(days=2)
    item = next(i for i in plan_cycle(snap.events,snap.fixtures,START,spotlight_now=as_of)["items"] if i["number"]==25)
    assert item["gameweek"] == 17


def test_radar_preview_clock_is_after_live_snapshot(monkeypatch):
    from datetime import timezone
    from types import SimpleNamespace
    from vortex import bot, wednesday_delivery

    captured = []
    def collect():
        snap = SimpleNamespace(fetched_at=datetime.now(timezone.utc))
        captured.append(snap)
        return snap
    def publish(key, snap, now, **kwargs):
        assert key == RADAR and snap is captured[-1]
        assert timedelta(0) <= now - snap.fetched_at <= timedelta(minutes=20)
        assert kwargs["preview"] and kwargs["telegram"] is None and kwargs["discord"] is None
        return 0
    monkeypatch.setattr(bot, "collect_snapshot", collect)
    monkeypatch.setattr(bot, "read_state", lambda path: {})
    monkeypatch.setattr(wednesday_delivery, "publish", publish)
    assert bot.run("preview-" + RADAR) == 0


def test_transfer_radar_renders_missing_optional_fdr(tmp_path):
    from PIL import Image
    snap = snapshot()
    snap.fixtures[0]["team_h_difficulty"] = None
    board = build_for(RADAR,snap,NOW,forecast_loader=lambda *_:{})
    assert board["facts"]["method"] == "official-transfer-trends"
    assert all(row["games"][0][0][2] is None for row in board["facts"]["rows"])
    with Image.open(render(board,snap,tmp_path/"missing-fdr.png")) as im:
        assert im.size == (7680,4320)
        assert im.info["vortex_graphic_number"] == "25/32"
