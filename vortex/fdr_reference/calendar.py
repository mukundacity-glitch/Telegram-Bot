"""Automatic gameweek counts, unassigned fixtures and fixture swings."""
from __future__ import annotations

from statistics import mean


def build(teams: list[dict], events: list[dict], fixtures: list[dict], previous: dict, stamp: str) -> list[dict]:
    """Detect schedule changes without inventing a cup/weather/broadcast cause."""
    result = []
    old = previous.get("calendar", {})
    for team in teams:
        unassigned = [f["id"] for f in fixtures if f.get("event") is None and team["id"] in (f["team_h"], f["team_a"])]
        for event in events:
            games = [f for f in fixtures if f.get("event") == event["id"] and team["id"] in (f["team_h"], f["team_a"])]
            key = f"{team['id']}:{event['id']}"
            kind = "blank" if not games else "double" if len(games) > 1 else "normal"
            moved = [f["id"] for f in games if str(f["id"]) in previous.get("fixtures", {}) and any(previous["fixtures"][str(f["id"])].get(k) != f.get(k) for k in ("event", "kickoff_time"))]
            detail = "Fixture count from official event assignments. Cause not supplied by FPL; human confirmation required." if kind != "normal" or moved else "Official fixture assignment"
            if unassigned:
                detail += " Unassigned fixtures exist; a blank is provisional."
            result.append({"key": key, "gameweek": event["id"], "team_id": team["id"], "team": team["name"], "fixtures_in_gw": len(games),
                           "gw_type": kind, "fixture_ids": [f["id"] for f in games], "unassigned_fixture_ids": unassigned,
                           "reason_code": "OTHER" if kind != "normal" or moved else "", "reason_detail": detail,
                           "source": "official FPL fixtures", "first_detected_utc": old.get(key, {}).get("first_detected_utc", stamp),
                           "last_confirmed_utc": stamp, "cause_confidence": "unknown" if kind != "normal" or moved else "not applicable",
                           "schedule_confidence": "provisional" if unassigned else "official assignment", "moved_fixture_ids": moved})
    return result


def swings(rows: list[dict], teams: list[dict], weeks: list[int], window: int, threshold: float) -> dict:
    """Compare adjacent runs on unrounded fixture-average difficulty; blanks are not easy."""
    result = {}
    for team in teams:
        for index in range(window, len(weeks) - window + 1):
            earlier = [r["overall_fdr"] for r in rows if r["team_id"] == team["id"] and r["gameweek"] in weeks[index - window:index]]
            later = [r["overall_fdr"] for r in rows if r["team_id"] == team["id"] and r["gameweek"] in weeks[index:index + window]]
            if earlier and later:
                change = mean(later) - mean(earlier)
                if abs(change) >= threshold:
                    result[f"{team['id']}:{weeks[index]}"] = {"direction": "harder" if change > 0 else "easier", "change": change}
    return result
