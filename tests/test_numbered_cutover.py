from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from vortex import scheduled_dispatch as dispatch
from vortex.graphic_numbers import UPDATED_POSTS, updated_label
from vortex.schedule import WEEKLY_TIMES
from vortex.outbox import run as replay
from vortex.autonomous_runner import run as old_editorial


def test_all_kept_edition_numbers_are_permanent():
    assert len(set(UPDATED_POSTS)) == len(UPDATED_POSTS) == 32
    assert [updated_label(key) for key in UPDATED_POSTS] == [
        f"{i}/32" for i in range(1, 33)
    ]
    assert set(WEEKLY_TIMES) == set(UPDATED_POSTS) - {
        "migrated-confirmed-price", "price-prediction", "news-rotation-planner",
        "fri-transfer-radar", "confirmed-transfer-desk", "deadline-market-forecast",
    }


def test_retired_replay_and_manual_editorial_cannot_deliver(monkeypatch):
    monkeypatch.setenv("FPL_REFRESHED_ONLY", "true")
    with pytest.raises(ValueError, match="Static queued posts are retired"):
        replay()
    assert old_editorial(edition="value-board", manual=True)["posted"] == 0


def test_no_retired_regular_weekend_posts(monkeypatch):
    monkeypatch.setenv("FPL_REFRESHED_ONLY", "true")
    monkeypatch.setenv("FPL_SUNDAY_REFRESHED", "true")
    east = ZoneInfo("America/New_York")
    when = datetime(2026, 12, 13, 22, tzinfo=east)
    assert {j[2] for j in dispatch.legacy_jobs(when, {}, {})} == {
        "sun-defcon-attack", "sun-suspension-watch", "sun-rank-climb"
    }
    assert list(dispatch.legacy_jobs(when.replace(day=12), {}, {})) == []


def test_production_has_no_legacy_publish_options():
    workflow = Path(".github/workflows/telegram-daily.yml").read_text()
    assert "FPL_REFRESHED_ONLY: 'true'" in workflow
    assert "python -m vortex.migrated_reports" not in workflow
    assert "python -m vortex.autonomous_runner --manual" not in workflow
    assert "\n          - value-board\n" not in workflow
