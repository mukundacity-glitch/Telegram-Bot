"""Verified MY-FPL-DATA consumer, pinned to 99bbd5471c3224e43cb50a55d90f6d82e8aa65b6."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

from ..fpl import upcoming_deadline
from .current import fetch_current

SOURCE = "https://github.com/mukundacity-glitch/MY-FPL-DATA"
LABEL = "VORTEX ESTIMATES • MY-FPL-DATA"


def align(doc, snapshot, weeks):
    """Only consume a complete edition matching the live schedule and roster."""
    tables = doc["tables"]
    live = {f["id"]: (f["event"], f["team_h"], f["team_a"])
            for f in snapshot.fixtures if f.get("event") in weeks and not f.get("started")
            and not f.get("finished")}
    teams = {r["fixture_id"]: r for r in tables["team_fixture"] if r["gameweek"] in weeks}
    if not live or live != {fid: (r["gameweek"], r["home_team_id"], r["away_team_id"])
                            for fid, r in teams.items()}:
        raise ValueError("Fixture change since forecast")
    roster = {r["player_id"]: r["team_id"] for r in doc["roster"]}
    if roster != {p["id"]: p["team"] for p in snapshot.players}:
        raise ValueError("Roster change since forecast")
    if any(r["coverage"] == "pending" for r in tables["player_gameweek"] if r["gameweek"] in weeks):
        raise ValueError("Pending forecast coverage")
    players = {}
    for r in tables["player_fixture"]:
        if r["gameweek"] in weeks:
            players.setdefault(str(r["player_id"]), {"fixtures": []})["fixtures"].append({
                "fixture_id": r["fixture_id"], "gw": r["gameweek"],
                "xpts": r["analytical_xpts"], "expected_minutes": r["expected_minutes"]})
    return {"players": players, "teams": teams, "model_version": LABEL}


def load(snapshot, now, weeks):
    from ..local_projection import configured
    if configured():
        return None  # A private staged edition takes precedence over a remote one.
    from hub_inputs import planning, full
    try:
        view = planning(dict(events=snapshot.events, elements=snapshot.players),
                        snapshot.fixtures, now=now)
        if view["receipt"]["start_gameweek"] != snapshot.gameweek():
            raise ValueError("Hub gameweek mismatch")
        edition = align(full(view), snapshot, weeks)
        edition["digest"] = view["receipt"]["forecast_sha256"]
        print("MY-FPL-DATA verified planning inputs", edition["digest"])
        return edition
    except (OSError, ValueError, KeyError, TypeError, EOFError) as exc:
        print("::warning::Planning inputs rejected. Trying full artifact:", type(exc).__name__)
    token = os.getenv("FPL_DATA_READ_TOKEN", "").strip()
    if not token:
        return None
    try:
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "edition"
            receipt = fetch_current(root, token=token, now=now)
            if (receipt["start_gameweek"] != snapshot.gameweek()
                    or upcoming_deadline(snapshot) is None):
                raise ValueError("Gameweek mismatch")
            from .verify_forecast import stamp
            if stamp(receipt["target_deadline"]) != upcoming_deadline(snapshot):
                raise ValueError("Deadline mismatch")
            edition = align(json.loads((root/"current-predictions.json").read_bytes()), snapshot, weeks)
            edition["digest"] = receipt["forecast_sha256"]
            return edition
    except (OSError, ValueError, KeyError, TypeError, BadZipFile, StopIteration) as exc:
        print(f"::warning::MY-FPL-DATA unavailable ({type(exc).__name__}). No draft values used.")
        return None


def apply_points(edition, players, fixtures, weeks):
    """Replace an entire pool together. Never mix players from two models."""
    rows = {(int(pid), r["fixture_id"]): r["xpts"]
            for pid, data in edition["players"].items() for r in data["fixtures"]}
    if any((p["id"], f["fixture_id"]) not in rows
           for p, games in zip(players, fixtures, strict=True) for f in games if not f.get("blank")):
        return None
    values = []
    for player, games in zip(players, fixtures, strict=True):
        for f in games:
            if not f.get("blank"):
                f["estimated_xpts"] = rows[player["id"], f["fixture_id"]]
        values.append([sum(f["estimated_xpts"] for f in games
                           if not f.get("blank") and f["gw"] == week) for week in weeks])
    return values
