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
