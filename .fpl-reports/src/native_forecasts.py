"""Reuse the existing VORTEX fixture forecast pipeline without inventing odds."""
from datetime import timedelta
from math import exp, isfinite
from src.market_odds import _utc
from src.projected_goals import eligible_slate, poisson


def model_rows(snapshot, now):
    from vortex.fpl import FplSnapshot
    from vortex.editorial_inputs import RequiredInput, verified_feed
    from vortex.autonomous_content import _team_rows
    from vortex.evening_intelligence import _official_xg_fallback

    gw, fixtures, teams = eligible_slate(snapshot, now)
    native = FplSnapshot(snapshot["bootstrap"]["elements"], teams,
                         snapshot["bootstrap"]["events"], snapshot["fixtures"],
                         _utc(snapshot["fetched_at"]))
    if native.gameweek() != gw:
        raise ValueError("Native forecast gameweek differs from official draft")
    try:
        feed = verified_feed(native, now)
        stamp = _utc(feed["generated_at"])
        rates = {team: {row["fixture_id"]: row["projected_goals"]
                         for row in _team_rows(feed, native, team)}
                 for team in teams}
        source = "VORTEX model"
    except RequiredInput:
        # The same official-xG fallback already used by the native Telegram
        # Wednesday board. It is a model, never a bookmaker quote.
        native_rows = _official_xg_fallback(native, [gw])
        rates = {team: {row["fixture_id"]: row["projected_goals"]
                         for row in native_rows[team][gw]}
                 for team in teams}
        stamp = native.fetched_at
        source = "Official FPL xG model"
    if not timedelta(0) <= now - stamp <= timedelta(hours=3):
        # A native model may finish after the caller's original timestamp;
        # validate again using actual completion time, not a fabricated stamp.
        from datetime import datetime, timezone
        checked = datetime.now(timezone.utc)
        if not timedelta(0) <= checked - stamp <= timedelta(hours=3):
            raise ValueError("Native forecast timestamp is stale")
    rows = []
    for f in fixtures:
        fid, h, a = f["id"], f["team_h"], f["team_a"]
        hg, ag = rates[h][fid], rates[a][fid]
        if not all(type(x) in (int, float) and isfinite(x) and 0 <= x <= 12 for x in (hg, ag)):
            raise ValueError("Invalid native projected goals")
        hm, am = poisson(hg), poisson(ag)
        hs, aws = max(range(len(hm)), key=hm.__getitem__), max(range(len(am)), key=am.__getitem__)
        for team, opp, venue, goals, rival, score in (
            (h, a, "H", hg, ag, (hs, aws)), (a, h, "A", ag, hg, (aws, hs))):
            rows.append({"team": teams[team], "opponent": teams[opp], "venue": venue,
                         "goals": goals, "cs": exp(-rival), "score": score,
                         "exact": hm[hs]*am[aws], "fixture": fid})
    active = {row["team"]["id"] for row in rows}
    rows.extend({"team": team, "opponent": None} for team in teams.values()
                if team["id"] not in active)
    return gw, rows, stamp, source
