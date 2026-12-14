from datetime import date, timedelta
import json

from PIL import Image
import pytest

from vortex import friday_decisions as friday
from vortex.edition_audit import coverage
from vortex.fixture_dispatch import release
from vortex.fixture_schedule import eastern_at, plan_cycle
from vortex.fpl import FplSnapshot
from vortex.schedule import SLOT_CRONS, resolve_slot
from vortex.wednesday_delivery import publish


START = date(2026,12,15)
NOW = eastern_at(date(2026,12,18),12)
DEADLINE = NOW + timedelta(days=1)


def snapshot():
    events = [dict(id=w, is_next=w==16, deadline_time=(DEADLINE+timedelta(weeks=w-16)).isoformat())
              for w in range(16,19)]
    fixtures = [dict(id=w, event=w, team_h=1, team_a=2, team_h_difficulty=2, team_a_difficulty=4,
                     kickoff_time=(DEADLINE+timedelta(weeks=w-16,hours=2)).isoformat()) for w in range(16,19)]
    players = [dict(id=i, team=1, web_name=name, minutes=720,status="a", element_type=i,
                    ep_next=str(3+i/2), now_cost=50+i, transfers_in_event=1700*i)
               for i,name in enumerate(("Test keeper","Test defender","Test midfielder","Test forward"),1)]
    return FplSnapshot(players,{1:dict(short_name="AAA"),2:dict(short_name="BBB")},events,fixtures,NOW)


@pytest.mark.parametrize("number,key",[(24,friday.FREE_HIT),(25,friday.RADAR)])
def test_new_cycle_routes_and_renders(tmp_path,number,key):
    snap = snapshot()
    plan = plan_cycle(snap.events,snap.fixtures,START)
    item = next(i for i in plan["items"] if i["number"] == number)
    assert item["status"] == "planned" and item["gameweek"] == 16
    with release(key,NOW.date(),DEADLINE):
        cron = next(c for c,k in SLOT_CRONS.items() if k==key)
        assert resolve_slot("auto",cron,NOW) == key
        path = publish(key,snap,NOW,journal=tmp_path/"unused",assets=tmp_path,preview=True)
    with Image.open(path) as im:
        assert im.info["vortex_graphic_number"] == f"{number}/32"
        assert im.size == (7680,4320)
    board = friday.build_for(key,snap,NOW)
    assert "GW16" in board["caption"] and "GW15" not in board["caption"]
    snap.events[0]["is_next"] = False
    fallback = friday.build_for(key,snap,NOW,forecast_loader=lambda *_:{})
    assert "GW16" in fallback["caption"]
    if key == friday.FREE_HIT:
        assert fallback["facts"]["method"] == "minutes"
        assert "not a next-GW prediction" in fallback["caption"]
    else:
        assert fallback["facts"]["method"] == "official-transfer-trends"


def test_coverage_counts_distinct_dual_receipts(tmp_path):
    both = dict(delivered=True, telegram_message_id=1, discord_delivered=True, discord_message_id=2,
                telegram_delivered_at=NOW.isoformat(), discord_delivered_at=NOW.isoformat())
    (tmp_path/"deliveries.json").write_text(json.dumps({"2026-12-18:elite":both,
        "2026-12-18:daily_stats":dict(both,discord_delivered=False)}))
    (tmp_path/"transferdesk_receipts.json").write_text(json.dumps({"transfer-desk:a":both,"transfer-desk:b":both}))
    assert coverage(tmp_path,NOW) == {1,28}
    assert coverage(tmp_path,NOW+timedelta(days=7)) == set()


def test_all_32_editions_have_a_route():
    from vortex.fixture_dispatch import ANCHORED
    from vortex.graphic_numbers import UPDATED_POSTS
    assert ANCHORED == {11,12,13,28,29}
    assert len(set(UPDATED_POSTS)) == 32
    for number, key in enumerate(UPDATED_POSTS, 1):
        assert number in ANCHORED or key in SLOT_CRONS.values(), key
    snap = snapshot()
    plan = plan_cycle(snap.events,snap.fixtures,START)
    assert {i["number"] for i in plan["items"] if i["at"]} == set(range(1,33)) - {12,28}


def test_spotlight_precedes_early_deadline_and_excludes_retired_receipt(tmp_path):
    snap = snapshot()
    early = eastern_at(date(2026,12,18),9)
    snap.events[0]["deadline_time"] = early.isoformat()
    item = next(i for i in plan_cycle(snap.events,snap.fixtures,START)["items"] if i["number"] == 24)
    from datetime import datetime
    assert item["status"] == "planned"
    assert datetime.fromisoformat(item["at"]) < early-timedelta(hours=1)
    both = dict(delivered=True, telegram_message_id=1, discord_delivered=True,
                discord_message_id=2, telegram_delivered_at=NOW.isoformat(),
                discord_delivered_at=NOW.isoformat())
    (tmp_path/"deliveries.json").write_text(json.dumps({"daily-price-warning-20261218T2300Z":both}))
    assert coverage(tmp_path,NOW) == set()


def test_free_hit_planning_uses_actual_form_when_ep_next_missing_or_misaligned(tmp_path):
    snap = snapshot()
    snap.events[0]["is_next"] = False
    for player in snap.players:
        player["form"] = str(player["id"] + 0.5)
        player["ep_next"] = "99"
    snap.fixtures[0]["team_h_difficulty"] = None
    board = friday.build_for(friday.FREE_HIT,snap,NOW)
    assert board["facts"]["method"] == "form"
    assert all(r["points"] < 10 for r in board["facts"]["rows"])
    assert "not a next-GW prediction" in board["caption"]
    with Image.open(friday.render(board,snap,tmp_path/"form.png")) as im:
        assert im.size == (7680,4320)
    snap.events[0]["is_next"] = True
    for player in snap.players:
        player.pop("ep_next")
    assert friday.build_for(friday.FREE_HIT,snap,NOW)["facts"]["method"] == "form"
