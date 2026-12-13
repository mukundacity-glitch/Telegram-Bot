"""Read exact forecast numbers from a private, already-staged master edition.

This module never contacts GitHub or uploads the copy. Set FPL_LOCAL_FORECAST_DIR
to a private directory containing the producer's gzip and receipt together.
"""
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
import gzip
import json
import math
import os
import re

from .fpl import upcoming_deadline

_MAX_EXPANDED = 64 * 1024 * 1024
_SCOPE = "verified_live_draft_no_consumer_activation"
_DRAFT_SCOPE = "fresh_draft_forecast_no_model_promotion"
_REPO = "https://github.com/mukundacity-glitch/MY-FPL-DATA"


class UnusableLocalProjection(ValueError):
    """Missing, expired, inconsistent or unauthenticated local edition."""


def configured():
    return bool(os.getenv("FPL_LOCAL_FORECAST_DIR", "").strip())


def _check(test, reason):
    if not test:
        raise UnusableLocalProjection(reason)


def _stamp(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    _check(stamp.tzinfo is not None, "Forecast time lacks timezone")
    return stamp


def _season(deadline):
    start = deadline.year - (deadline.month < 7)
    return f"{start}-{(start + 1) % 100:02d}"


def edition(snapshot, now, root=None):
    """Validate the sealed file and project only known official fixture/player IDs."""
    root = Path(root or os.environ["FPL_LOCAL_FORECAST_DIR"].strip())
    try:
        with (root / "receipt.json").open("rb") as handle:
            receipt_bytes = handle.read(32769)
        _check(len(receipt_bytes) <= 32768, "Forecast receipt exceeds maximum size")
        receipt = json.loads(receipt_bytes)
        deadline = upcoming_deadline(snapshot)
        gw = snapshot.gameweek()
        _check(receipt["schema_version"] == 1 and receipt["scope"] == _SCOPE,
               "Unexpected master forecast receipt")
        _check(deadline is not None and receipt["start_gameweek"] == gw
               and receipt["season"] == _season(deadline)
               and _stamp(receipt["target_deadline"]) == deadline,
               "Forecast does not match the open official gameweek")
        generated = _stamp(receipt["calculated_at"])
        clock = max(now, snapshot.fetched_at)
        _check(generated <= clock < deadline and clock - generated <= timedelta(hours=12),
               "Forecast copy is stale, future-dated or post-deadline")
        _check(re.fullmatch(r"[0-9]{5,20}", str(receipt["run_id"]))
               and str(receipt["run_attempt"]).isdigit()
               and int(receipt["run_attempt"]) >= 1
               and re.fullmatch(r"[0-9a-f]{40}", receipt["engine_commit"]),
               "Forecast run identity is missing")
        with gzip.open(root / "current-predictions.json.gz", "rb") as handle:
            raw = handle.read(_MAX_EXPANDED + 1)
        _check(len(raw) <= _MAX_EXPANDED and sha256(raw).hexdigest() == receipt["forecast_sha256"],
               "Forecast checksum or size mismatch")
        doc = json.loads(raw)
        meta, tables = doc["metadata"], doc["tables"]
        _check(meta["scope"] == _DRAFT_SCOPE and receipt["through_gameweek"] == 38
               and all(meta[k] == receipt[k] for k in ("season", "start_gameweek",
                   "through_gameweek", "calculated_at", "target_deadline",
                   "provider_commit", "selected_math"))
               and meta["official_source_sha256"] == receipt["source_sha256"],
               "Forecast receipt disagrees with the edition")
        _check(set(tables) == {"player_fixture", "player_gameweek", "player_horizon", "team_fixture"}
               and receipt["rows"] == {key: len(rows) for key, rows in tables.items()},
               "Forecast coverage is incomplete")
        model = meta["selected_math"]["player_forecast"]
        _check(isinstance(model, str) and model.startswith("VORTEX-"), "Missing approved forecast model")
        official_players = {p["id"]: p["team"] for p in snapshot.players}
        official_fixtures = {f["id"]: f for f in snapshot.fixtures
                             if type(f.get("event")) is int and f["event"] >= gw and not f.get("finished")}
        official_next = {fid for fid, f in official_fixtures.items() if f["event"] == gw}
        team_fixtures = {}
        for row in tables["team_fixture"]:
            fid = row["fixture_id"]
            _check(fid not in team_fixtures, "Duplicate model team fixture")
            team_fixtures[fid] = row
        _check(official_next and official_next <= team_fixtures.keys(),
               "Forecast misses upcoming official fixtures")
        for fid in official_next:
            official, team = official_fixtures[fid], team_fixtures[fid]
            _check((team["gameweek"], team["home_team_id"], team["away_team_id"]) ==
                   (official["event"], official["team_h"], official["team_a"]),
                   "Forecast fixture pairing changed")
        result, seen = {}, set()
        for row in tables["player_fixture"]:
            pid, fid = row["player_id"], row["fixture_id"]
            key = (pid, fid)
            _check(key not in seen, "Duplicate player fixture projection")
            seen.add(key)
            official = official_fixtures.get(fid)
            club = official_players.get(pid)
            if official is None or club not in (official["team_h"], official["team_a"]):
                continue   # Unknown/rescheduled/transferred rows are never published as current.
            team = team_fixtures.get(fid)
            if (team is None or row["gameweek"] != official["event"]
                    or (team["gameweek"], team["home_team_id"], team["away_team_id"]) !=
                    (official["event"], official["team_h"], official["team_a"])):
                continue
            pts, mins = row["fixture_expected_points"], row["expected_minutes"]
            _check(type(pts) in (int, float) and math.isfinite(pts) and -20 <= pts <= 200
                   and type(mins) in (int, float) and math.isfinite(mins) and 0 <= mins <= 90
                   and type(row["analytical_xpts"]) in (int, float)
                   and math.isclose(pts, row["analytical_xpts"], abs_tol=1e-7, rel_tol=1e-9),
                   "Invalid master projection numbers")
            result[key] = {"fixture_id": fid, "gw": row["gameweek"], "xpts": pts,
                           "expected_minutes": mins, "model": model}
        _check(result and official_next <= {fid for _, fid in result},
               "Forecast has no matching upcoming player projections")
        provenance = f"{_REPO}/actions/runs/{receipt['run_id']}"
        return result, generated.isoformat(), model, provenance
    except UnusableLocalProjection:
        raise
    except (OSError, EOFError, KeyError, AttributeError, TypeError, ValueError, OverflowError) as exc:
        raise UnusableLocalProjection("Private local forecast files missing or invalid") from exc


def editorial_payload(snapshot, now):
    projections, stamp, model, source = edition(snapshot, now)
    players = {}
    for (pid, _), row in projections.items():
        players.setdefault(str(pid), {"fixtures": []})["fixtures"].append(row)
    return {"gw": snapshot.gameweek(), "generated_at": stamp, "model_version": model,
            "methodology_url": source, "private_edition": True, "players": players}


def fixture_points(snapshot, now):
    rows, _, model, _ = edition(snapshot, now)
    return {key: {"gw": row["gw"], "xpts": row["xpts"], "model": model}
            for key, row in rows.items() if 0 <= row["xpts"] <= 40}
