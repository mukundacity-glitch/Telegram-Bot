from dataclasses import replace
from datetime import datetime, timedelta, timezone
import re
from zoneinfo import ZoneInfo

import pytest

from vortex.fpl import FplSnapshot
from vortex.fri_fixture_run import KEY, build, rank_clubs
from vortex.schedule import legacy_slots, weekly_board_due

WEEKS = range(15, 20)
NOW = datetime.now(timezone.utc)


def data():
    teams = {i: {"short_name": str(i), "name": f"Team {i:02}", "code": i}
             for i in range(1, 21)}
    matches = [dict(id=w*100+i, event=w, team_h=i, team_a=i+10,
                    team_h_difficulty=2 if i==1 else 3, team_a_difficulty=4)
               for w in WEEKS for i in range(1, 11)]
    matches += [dict(id=w, event=w, team_h=1, team_a=11, finished=True,
                     kickoff_time=f"2026-11-{w:02}T18:00:00Z") for w in range(10,15)]
    players = [dict(id=p, code=p, team=1, element_type=p, status="a", transfers_in_event=500*p,
                    minutes=450, total_points=21, now_cost=55, web_name=f"Player {p}")
               for p in range(1, 5)]
    events = [dict(id=w, deadline_time=(NOW+timedelta(days=1+(w-15)*7)).isoformat())
              for w in WEEKS]
    return FplSnapshot(players, teams, events, matches, NOW)


def payload():
    return {"generated_at": NOW.isoformat(), "gw": 15, "model_version": "VORTEX TEST",
            "methodology_url": "https://example.com/",
            "players": {str(p): {"fixtures": [dict(fixture_id=w*100+1, gw=w,
                                              xpts=8-p, expected_minutes=78)
                                     for w in WEEKS]} for p in range(1,5)}}


def histories(pid):
    return {"history": [dict(fixture=w, starts=1, minutes=80) for w in range(10,15)]}


def board(snapshot, model=None):
    return build(snapshot, NOW, model_payload=model or payload(), load_history=histories)


def test_five_week_caption_and_official_home_away():
    snapshot = data()
    b = board(snapshot)
    first, second = b["facts"]["clubs"][:2]
    assert (first["rank"], first["average"], first["fixtures"][0][2:]) == (1,"2.00",("11","H",2))
    assert second["rank"] == 2
    assert len(b["facts"]["picks"]) == 4
    assert re.findall(r"#[A-Za-z]+", b["caption"]) == ["#FPL", "#FPLCommunity", "#FPLVortex"]
    assert b["caption"].startswith("26/32 • Team 01 have the easiest run")
    changed = list(snapshot.fixtures)
    changed[0] = {**changed[0], "team_h_difficulty": 7}
    with pytest.raises(ValueError, match="difficulty"):
        rank_clubs(replace(snapshot, fixtures=changed), WEEKS)
    with pytest.raises(ValueError, match="coverage"):
        rank_clubs(replace(snapshot, fixtures=[m for m in snapshot.fixtures if m["event"] != 17]), WEEKS)
    with pytest.raises(ValueError, match="deadline"):
        build(snapshot, NOW + timedelta(days=2))


def test_real_tie_and_rescheduled_matches():
    snapshot = data()
    tied = [dict(f, team_h_difficulty=2) if f["team_h"]==2 else f for f in snapshot.fixtures]
    out = board(replace(snapshot, fixtures=tied))
    assert [x["rank"] for x in out["facts"]["clubs"][:3]] == [1,1,3]
    assert "share the easiest run" in out["caption"]
    moved = [dict(f, event=16) if f["id"]==1501 else f for f in tied]
    lead = rank_clubs(replace(snapshot, fixtures=moved), WEEKS)[0]
    assert lead["average"] == "2.00" and len(lead["fixtures"]) == 5
    assert [m[0] for m in lead["fixtures"]][:2] == [16,16]


def test_friday_five_eastern_both_offsets(monkeypatch):
    monkeypatch.setenv("FPL_FRIDAY_REFRESHED","true")
    for month, day, utc_hour in ((12,11,22),(7,10,21)):
        due = datetime(2026, month, day, utc_hour, tzinfo=timezone.utc)
        assert due.astimezone(ZoneInfo("America/New_York")).hour == 17
        assert legacy_slots(due)[KEY] == (17,0)
        assert weekly_board_due(KEY,due)
        assert not weekly_board_due(KEY,due-timedelta(minutes=1))
        assert not weekly_board_due(KEY,due+timedelta(days=1))



def test_starter_minutes_and_xpts_outrank_popularity():
    model = payload()
    model["players"]["1"]["fixtures"][0]["expected_minutes"] = 74.99
    # Player 3 did start, but did not last 75 minutes in any recent game.
    def history(pid):
        hold = histories(pid)
        if pid == 3:
            for row in hold["history"]:
                row["minutes"] = 70
        return hold
    result = build(data(), NOW, model_payload=model, load_history=history)
    picks = result["facts"]["picks"]
    assert [p["id"] for p in picks] == [2,4]
    assert [p["xpts"] for p in picks] == [30,20]
    assert [p["transfer_rank"] for p in picks] == [3,1]
    assert all(p["xmins"] == 78 and p["starts"] == 5 for p in picks)


def test_holds_missing_stale_research_and_mismatched_model(monkeypatch):
    monkeypatch.delenv("FPL_EDITORIAL_MODEL_URL", raising=False)
    with pytest.raises(RuntimeError, match="verified VORTEX"):
        build(data(), NOW)
    for k, v in (("output_mode", "RESEARCH_ONLY_NOT_ACTIONABLE"), ("publishable", False),
                 ("model_version", "Official EP_NEXT")):
        with pytest.raises(RuntimeError, match="publishable VORTEX"):
            board(data(), {**payload(), k: v})
    with pytest.raises(RuntimeError, match="stale"):
        board(data(), {**payload(), "generated_at": (NOW-timedelta(hours=4)).isoformat()})
    model = payload()
    model["players"]["1"]["fixtures"][0]["gw"] = 16
    with pytest.raises(RuntimeError, match="cannot be verified"):
        board(data(), model)
    model = payload()
    del model["players"]["1"]["fixtures"][0]["expected_minutes"]
    with pytest.raises(RuntimeError, match="cannot be verified"):
        board(data(), model)


def test_official_delivery_without_model(monkeypatch, tmp_path):
    from PIL import Image
    from vortex import fri_fixture_run, wednesday_delivery
    from vortex.numbered_copy import manager_copy

    monkeypatch.delenv("FPL_EDITORIAL_MODEL_URL", raising=False)
    def no_network(*args, **kwargs):
        pytest.fail("Official-only fallback must not fetch model, history, or graphics")
    monkeypatch.setattr(fri_fixture_run, "verified_player_feed", no_network)
    monkeypatch.setattr(fri_fixture_run, "_official", no_network)
    monkeypatch.setattr(fri_fixture_run, "_asset", no_network)
    snap = data()
    for fixture in snap.fixtures:
        if fixture["id"] == 1501:
            fixture.update(event=16, team_h_difficulty=4)
    result = fri_fixture_run.delivery_board(snap, NOW)
    assert result["facts"]["picks"] == []
    assert "model_version" not in result["facts"]
    copy = manager_copy(KEY, result["caption"])
    assert "2.40 per match" in copy and "4 of 5" in copy and "GW15 blank" in copy
    assert "official FDR" in copy and "xPts" not in copy and len(copy) <= 280

    graphic = wednesday_delivery.publish(KEY, snap, NOW, journal=tmp_path / "unused.json",
                                         assets=tmp_path, preview=True)
    with Image.open(graphic) as image:
        assert image.size == (7680, 4320)
        assert image.info["vortex_graphic_number"] == "26/32"
        assert image.format == "PNG"
    assert not (tmp_path / "unused.json").exists()


def test_delivery_prefers_verified_model_but_omits_stale_projections():
    from vortex.fri_fixture_run import delivery_board

    snap = data()
    fresh = delivery_board(snap, NOW, model_payload=payload(), load_history=histories)
    assert fresh == board(snap)
    expired = {**payload(), "generated_at": (NOW - timedelta(hours=4)).isoformat()}

    def no_history(player):
        pytest.fail("A stale feed must be rejected before consulting player histories")

    fallback = delivery_board(snap, NOW, model_payload=expired, load_history=no_history)
    assert fallback["facts"]["picks"] == []
    assert "model_version" not in fallback["facts"]
    assert "official FDR" in fallback["caption"] and "xPts" not in fallback["caption"]


def test_official_fallback_does_not_bypass_deadline_or_fixture_checks(monkeypatch):
    from vortex.fri_fixture_run import delivery_board

    monkeypatch.delenv("FPL_EDITORIAL_MODEL_URL", raising=False)
    snap = data()
    with pytest.raises(ValueError, match="deadline"):
        delivery_board(snap, NOW + timedelta(days=2))
    partial = replace(snap, fixtures=[m for m in snap.fixtures if m["event"] != 17])
    with pytest.raises(ValueError, match="coverage"):
        delivery_board(partial, NOW)


def test_master_ranking_keeps_official_tiles(monkeypatch):
    from vortex import my_fpl_data
    from vortex.fri_fixture_run import delivery_board
    snap = data()
    teams = {}
    for match in snap.fixtures:
        row = {}
        for side in ("home", "away"):
            score = 1 if side == "away" and match["team_a"] == 11 else 3
            row.update({f"attack_fdr_{side}": score, f"defence_fdr_{side}": score+1,
                        f"overall_fdr_{side}": score+.5})
        teams[match["id"]] = row
    monkeypatch.setattr(my_fpl_data, "load", lambda *a: dict(
        teams=teams, players={}, model_version=my_fpl_data.LABEL, digest="abc"))
    board = delivery_board(snap, NOW)
    lead = board["facts"]["clubs"][0]
    assert lead["id"] == 11 and lead["average"] == "1.50"
    assert lead["fixtures"][0][-1] == 4
    assert "VORTEX estimates" in board["caption"]
