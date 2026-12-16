"""Validate a live master edition without recomputing or promoting predictions."""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path

MAX_AGE = timedelta(hours=12)
TABLE_KEYS = {
    "player_fixture": ("player_id", "fixture_id"),
    "player_gameweek": ("player_id", "gameweek"),
    "player_horizon": ("player_id",),
    "team_fixture": ("fixture_id",),
}

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def stamp(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(result.utcoffset() is not None, "Missing timezone")
    return result

def index(rows, keys):
    require(isinstance(rows, list) and bool(rows), "Empty required table")
    out = {}
    for row in rows:
        key = tuple(row[k] for k in keys)
        require(all(type(k) is int and k > 0 for k in key) and key not in out,
                "Duplicate or invalid identity")
        out[key] = row
    return out

def finite(value, lo, hi):
    require(type(value) in (float, int) and math.isfinite(value) and lo <= value <= hi,
            "Invalid numeric forecast")
    return value

def equal(a, b):
    require(math.isclose(a, b, abs_tol=1e-7, rel_tol=1e-9), "Forecast totals disagree")

def validate(directory, *, now=None, season=None, gameweek=None, deadline=None):
    now = now or datetime.now(timezone.utc)
    root = Path(directory)
    raw = (root / "current-predictions.json").read_bytes()
    def reject(value):
        raise ValueError("Nonfinite JSON token: " + value)
    doc = json.loads(raw, parse_constant=reject)
    receipt = json.loads((root / "receipt.json").read_bytes(), parse_constant=reject)
    m, tables = doc["metadata"], doc["tables"]
    require(receipt["schema_version"] == 1 and
            receipt["scope"] == "verified_live_draft_no_consumer_activation" and
            m["scope"] == "fresh_draft_forecast_no_model_promotion", "Wrong forecast scope")
    require(hashlib.sha256(raw).hexdigest() == receipt["forecast_sha256"], "Checksum mismatch")
    for key in ("season", "start_gameweek", "through_gameweek", "calculated_at",
                "target_deadline", "provider_commit", "selected_math"):
        require(m[key] == receipt[key], "Receipt mismatch: " + key)
    require(m["official_source_sha256"] == receipt["source_sha256"], "Source identity mismatch")
    start = m["start_gameweek"]
    require(type(start) is int and 1 <= start <= 38 and m["through_gameweek"] == 38, "Wrong horizon")
    captured, target = stamp(m["calculated_at"]), stamp(m["target_deadline"])
    require(captured <= now < target and now - captured <= MAX_AGE, "Stale or post-deadline forecast")
    require(season is None or m["season"] == season, "Wrong season")
    require(gameweek is None or start == gameweek, "Wrong gameweek")
    require(deadline is None or target == deadline, "Wrong deadline")
    require(set(tables) == set(TABLE_KEYS) and receipt["rows"] ==
            {k: len(v) for k,v in tables.items()}, "Table count mismatch")
    ix = {k: index(tables[k], keys) for k,keys in TABLE_KEYS.items()}
    roster = index(doc["roster"], ("player_id",))
    require(set(ix["player_horizon"]) == set(roster), "Incomplete player horizon")
    require(set(ix["player_gameweek"]) == {(pid, gw) for pid, in roster
            for gw in range(start, 39)}, "Incomplete weekly coverage")
    grouped = defaultdict(list)
    for (pid, fid), row in ix["player_fixture"].items():
        team = ix["team_fixture"][(fid,)]
        require((pid,) in roster and row["gameweek"] == team["gameweek"] and
                roster[(pid,)]["team_id"] in (team["home_team_id"], team["away_team_id"]),
                "Player fixture identity mismatch")
        require((pid, row["gameweek"]) in ix["player_gameweek"], "Missing weekly row")
        finite(row["expected_minutes"], 0, 90)
        finite(row["fixture_expected_points"], -20, 200)
        equal(row["analytical_xpts"], row["fixture_expected_points"])
        grouped[(pid, row["gameweek"])].append(row)
    for key, row in ix["player_gameweek"].items():
        parts = grouped[key]
        require(row["fixture_count"] == len(parts), "Fixture count mismatch")
        require(row["coverage"] in ("complete", "blank", "pending"), "Unknown coverage")
        if row["coverage"] != "pending":
            equal(row["expected_minutes"], math.fsum(x["expected_minutes"] for x in parts))
            equal(row["analytical_xpts"], math.fsum(x["fixture_expected_points"] for x in parts))
            equal(row["analytical_xpts"], row["gameweek_expected_points"])
    for row in ix["team_fixture"].values():
        require(start <= row["gameweek"] <= 38, "Team fixture outside horizon")
        for side in ("home", "away"):
            attack = finite(row["attack_fdr_" + side], 1, 5)
            defence = finite(row["defence_fdr_" + side], 1, 5)
            equal(row["overall_fdr_" + side], (attack + defence) / 2)
            finite(row[side + "_clean_sheet_probability"], 0, 1)
            finite(row["model_lambda_" + side], 0, 40)
        equal(math.fsum(finite(row[k], 0, 1) for k in
              ("home_win_probability", "draw_probability", "away_win_probability")), 1)
    wildcard = doc["decisions"]["generic_wildcard_draft"]
    weeks = list(range(start, min(start+10, 39)))
    require(wildcard["analysis_gameweeks"] == weeks, "Wrong Wildcard horizon")
    pending = any(r["coverage"] == "pending" and r["gameweek"] in weeks
                  for r in ix["player_gameweek"].values())
    if pending:
        require(wildcard["status"] == "blocked_pending_schedule",
                "Wildcard must disclose pending schedule")
    else:
        require(wildcard["status"] == "ready" and
                len(wildcard["independent_weekly_xi_checks"]) == len(weeks),
                "Incomplete generic Wildcard validation")
    require(bool(doc["decisions"]["generic_free_hit_draft"]) and bool(doc["decisions"]["plans"]),
            "Missing generic Free Hit or lineup plans")
    return receipt

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("--season")
    p.add_argument("--gameweek", type=int)
    p.add_argument("--deadline", type=stamp)
    a = p.parse_args()
    r = validate(a.directory, season=a.season, gameweek=a.gameweek, deadline=a.deadline)
    print("Verified forecast edition:", r["forecast_sha256"], r["rows"])
