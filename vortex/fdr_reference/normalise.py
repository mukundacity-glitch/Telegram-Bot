"""Canonical match records from the user's verified FPL Core archive."""
from __future__ import annotations

from pathlib import Path

import pandas as pd


def matches(core: Path, model, boot: dict) -> list[dict]:
    """Keep results, xG quality flags and red-card indicators separate."""
    current = {model._vx_norm_team_name(t["name"]): int(t["id"]) for t in boot["teams"]}
    result = []
    seen = set()
    for season in sorted(core.iterdir()):
        roster = season / "teams.csv"
        if not roster.exists():
            continue
        teams = pd.read_csv(roster)
        codes = {int(r["code"]): model._vx_norm_team_name(r["name"]) for _, r in teams.iterrows()}
        for path in sorted((season / "By Tournament/Premier League").glob("GW*/matches.csv")):
            frame = pd.read_csv(path)
            for _, row in frame.iterrows():
                if str(row.get("finished")).lower() not in ("true", "1"):
                    continue
                identity = str(row["match_id"])
                if identity in seen:
                    raise ValueError(f"Duplicate archive match: {identity}")
                seen.add(identity)
                home, away = codes[int(row.home_team)], codes[int(row.away_team)]
                goals = [float(row.home_score), float(row.away_score)]
                if any(v < 0 or not v.is_integer() for v in goals):
                    raise ValueError("Invalid archive score")
                xg = [row.get("home_expected_goals_xg"), row.get("away_expected_goals_xg")]
                available = [pd.notna(v) and float(v) >= 0 for v in xg]
                result.append({"id": identity, "season": season.name, "kickoff": pd.to_datetime(row.kickoff_time, utc=True).isoformat(),
                               "home": current.get(home, model._vx_synthetic_legacy_team_id(home)),
                               "away": current.get(away, model._vx_synthetic_legacy_team_id(away)),
                               "home_goals": int(goals[0]), "away_goals": int(goals[1]),
                               "home_xg": float(xg[0]) if available[0] else None,
                               "away_xg": float(xg[1]) if available[1] else None,
                               "red_card": any(pd.notna(row.get(k)) and float(row.get(k)) > 0 for k in ("home_red_cards", "away_red_cards")),
                               "source": str(path.relative_to(core))})
    if not result:
        raise ValueError("No archive matches")
    return sorted(result, key=lambda r: (r["kickoff"], r["id"]))
