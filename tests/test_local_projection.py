import gzip
import hashlib
import json
from datetime import datetime, timedelta, timezone

import pytest
import requests

from vortex import local_projection as local
from vortex.editorial_inputs import RequiredInput, verified_player_feed
from vortex.fpl import FplSnapshot
from vortex.publication_rules import fetch_verified_xpts

NOW = datetime(2026, 12, 13, 16, 0, tzinfo=timezone.utc)
DEADLINE = datetime(2026, 12, 19, 11, 0, tzinfo=timezone.utc)


def snapshot():
    return FplSnapshot(players=[{"id": 7, "team": 3}], teams={},
                       events=[{"id": 15, "deadline_time": "2026-12-12T13:30:00Z"},
                               {"id": 16, "is_next": True, "deadline_time": DEADLINE.isoformat()}],
                       fixtures=[{"id": 155, "event": 16, "team_h": 3, "team_a": 10}],
                       fetched_at=NOW)


def fixture(root, generated=NOW - timedelta(hours=4), gw=16, deadline=DEADLINE, away=10):
    meta = {"season": "2026-27", "start_gameweek": gw, "through_gameweek": 38,
            "calculated_at": generated.isoformat(), "target_deadline": deadline.isoformat(),
            "provider_commit": "a" * 40, "selected_math": {"player_forecast": "VORTEX-V3"}}
    rows = {"player_fixture": [{"player_id": 7, "fixture_id": 155, "gameweek": gw,
                               "fixture_expected_points": 6.2719, "analytical_xpts": 6.2719,
                               "expected_minutes": 82.35}],
            "team_fixture": [{"fixture_id": 155, "gameweek": gw, "home_team_id": 3, "away_team_id": away}],
            "player_gameweek": [{"player_id": 7, "gameweek": gw}], "player_horizon": [{"player_id": 7}]}
    doc = {"metadata": {**meta, "scope": local._DRAFT_SCOPE, "official_source_sha256": "b" * 64},
           "tables": rows}
    body = json.dumps(doc).encode()
    receipt = {**meta, "scope": local._SCOPE, "schema_version": 1, "engine_commit": "f" * 40,
               "run_id": "12345678901", "run_attempt": "1", "forecast_sha256": hashlib.sha256(body).hexdigest(),
               "source_sha256": "b" * 64, "rows": {key: len(items) for key, items in rows.items()}}
    (root / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    (root / "current-predictions.json.gz").write_bytes(gzip.compress(body))


def test_uses_one_valid_local_edition_without_contacting_either_legacy_url(tmp_path, monkeypatch):
    fixture(tmp_path)
    monkeypatch.setenv("FPL_LOCAL_FORECAST_DIR", str(tmp_path))
    monkeypatch.setenv("FPL_EDITORIAL_MODEL_URL", "https://raw.githubusercontent.com/ignored")
    monkeypatch.setenv("FPL_XPTS_SNAPSHOT_URL", "https://raw.githubusercontent.com/ignored")
    monkeypatch.setattr(requests.Session, "get", lambda *a, **k: pytest.fail("network dependency"))
    f = verified_player_feed(snapshot(), NOW)
    p = f["players"]["7"]["fixtures"][0]
    assert (p["xpts"], p["expected_minutes"]) == (6.2719, 82.35)
    assert f["model_version"] == "VORTEX-V3"
    assert "12345678901" in f["methodology_url"]
    assert fetch_verified_xpts(NOW, snapshot())[(7, 155)]["xpts"] == p["xpts"]


@pytest.mark.parametrize("change,reason", [
    ({"gw": 15, "deadline": datetime(2026, 12, 12, 13, 30, tzinfo=timezone.utc)}, "open official gameweek"),
    ({"generated": NOW - timedelta(hours=13)}, "stale"),
    ({"generated": NOW + timedelta(minutes=1)}, "future-dated"),
    ({"away": 12}, "pairing changed"),
])
def test_rejects_wrong_week_staleness_and_fixture_mismatch(tmp_path, monkeypatch, change, reason):
    fixture(tmp_path, **change)
    monkeypatch.setenv("FPL_LOCAL_FORECAST_DIR", str(tmp_path))
    with pytest.raises(RequiredInput, match=reason):
        verified_player_feed(snapshot(), NOW)
    assert fetch_verified_xpts(NOW, snapshot()) == {}


def test_rejects_edited_bytes_and_partial_file_sets(tmp_path, monkeypatch):
    fixture(tmp_path)
    file = tmp_path / "current-predictions.json.gz"
    file.write_bytes(gzip.compress(b'{"invented": 1}'))
    monkeypatch.setenv("FPL_LOCAL_FORECAST_DIR", str(tmp_path))
    with pytest.raises(RequiredInput, match="checksum"):
        verified_player_feed(snapshot(), NOW)
    file.unlink()
    with pytest.raises(RequiredInput, match="missing or invalid"):
        verified_player_feed(snapshot(), NOW)
