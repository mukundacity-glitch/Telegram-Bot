from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from vortex.daily_price_observer import observe
from vortex.syndication import load_journal

DEADLINE = datetime(2026, 12, 8, tzinfo=timezone.utc)


def snapshot(at, deadline, costs):
    return SimpleNamespace(fetched_at=at, events=[], game_config={
        "settings": {"price_change_deadlines": [deadline.isoformat()]},
        "status": {"price_change_last_updated": at.isoformat()},
    }, players=[{"code": i+1, "now_cost": cost, "web_name": f"Player{i}"}
                for i, cost in enumerate(costs)])


def test_baseline_is_held_and_refreshes_verified_changes_without_a_publisher(tmp_path):
    path = tmp_path / "daily.json"
    now = DEADLINE-timedelta(minutes=12)
    observe(snapshot(now, DEADLINE, [50, 60, 70]), now, path)
    before = load_journal(path)["before"]
    early = DEADLINE+timedelta(minutes=5)
    observe(snapshot(early, DEADLINE+timedelta(days=1), [50, 59, 70]), early, path)
    assert "confirmed_preview" not in load_journal(path)
    after = DEADLINE+timedelta(minutes=20)
    observe(snapshot(after, DEADLINE+timedelta(days=1), [51, 59, 70]), after, path)
    verified = load_journal(path)
    assert verified["before"] == before
    assert [x["code"] for x in verified["confirmed_preview"]["rises"]] == [1]
    assert [x["code"] for x in verified["confirmed_preview"]["falls"]] == [2]


def test_verified_history_survives_next_daily_update(tmp_path):
    path = tmp_path / "daily.json"
    for offset, before_cost, after_cost in ((0,50,51),(1,51,52)):
        deadline = DEADLINE + timedelta(days=offset)
        before = deadline-timedelta(minutes=12)
        after = deadline+timedelta(minutes=20)
        observe(snapshot(before,deadline,[before_cost,60,70]),before,path)
        observe(snapshot(after,deadline+timedelta(days=1),[after_cost,60,70]),after,path)
    data = load_journal(path)
    assert len(data["confirmed_history"]) == 2
    assert data["confirmed_history"][DEADLINE.isoformat()]["rises"][0]["to_tenths"] == 51
    assert data["confirmed_preview"]["rises"][0]["to_tenths"] == 52
