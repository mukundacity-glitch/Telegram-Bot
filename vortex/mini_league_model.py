"""Official-input defender comparison for the Monday Mini-League Edge board."""
from __future__ import annotations
from datetime import timedelta, timezone
from itertools import permutations
from math import isfinite
from statistics import mean

from .graphic_numbers import updated_label
KEY = "mini-league-buy-hold"


def _number(value):
    try:
        n = float(value)
        return n if isfinite(n) else None
    except (TypeError, ValueError):
        return None


def build(snapshot, now):
    if now.tzinfo is None or not timedelta(0) <= now - snapshot.fetched_at <= timedelta(minutes=30):
        raise ValueError("A current official FPL snapshot is required")
    gw = snapshot.gameweek()
    if type(gw) is not int or not 1 <= gw <= 38:
        raise ValueError("No official upcoming gameweek")
    weeks = tuple(sorted(e["id"] for e in snapshot.events if type(e.get("id")) is int and e["id"] >= gw)[:5])
    if len(weeks) != 5 or weeks[0] != gw:
        raise ValueError("Five official upcoming gameweeks are required for a fair comparison")
    grids = {k: [] for k in snapshot.teams}
    for f in snapshot.fixtures:
        if f.get("event") not in weeks or f.get("finished"):
            continue
        home, away = f.get("team_h"), f.get("team_a")
        if home not in grids or away not in grids:
            raise ValueError("Unrecognized club in official fixture list")
        for club, rival, venue, field in (
            (home, away, "H", "team_h_difficulty"), (away, home, "A", "team_a_difficulty")
        ):
            fdr = f.get(field)
            tag = snapshot.teams[rival].get("short_name")
            if type(fdr) is int and 1 <= fdr <= 5 and tag:
                grids[club].append((f["event"], f.get("kickoff_time") or "", str(tag), venue, fdr))
    options = []
    for p in snapshot.players:
        if p.get("element_type") != 2 or p.get("status") != "a" or p.get("chance_of_playing_next_round") not in (None, 100):
            continue
        matches = sorted(grids.get(p.get("team"), []))
        current = [f for f in matches if f[0] == gw]
        if not current or len(set(f[0] for f in matches)) < 4:
            continue
        starts, minutes = _number(p.get("starts")), _number(p.get("minutes"))
        price, own, form = p.get("now_cost"), _number(p.get("selected_by_percent")), _number(p.get("form"))
        club = snapshot.teams.get(p.get("team"), {})
        code, portrait = snapshot.team_code(p), snapshot.photo_code(p)
        identity, display = p.get("id"), p.get("web_name")
        if (starts is None or starts < 5 or minutes is None or minutes < 450 or minutes / starts < 65
                or type(price) is not int or price <= 0 or own is None or not 0 <= own <= 100
                or form is None or form < 0 or type(identity) is not int or not display or not club.get("name")
                or not code or not portrait):
            continue
        toughest = sum(f[4] >= 4 for f in matches)
        minutes_sample = int(round(minutes/starts))
        concern = f"{toughest} tough fixture{'s' if toughest != 1 else ''}" if toughest else f"{minutes_sample} min/start"
        options.append({
            "id": identity, "club_id": p["team"], "name": str(display),
            "photo_code": portrait, "team_name": club["name"], "team_code": code,
            "price_tenths": price, "ownership": own,
            "avg_fdr": mean(f[4] for f in matches), "next_fdr": min(f[4] for f in current),
            "fixture": " + ".join(f"{f[2]} ({f[3]})" for f in current),
            "concern": concern, "form": form, "minutes": minutes,
        })
    comparisons = [(a,b) for a,b in permutations(options,2)
                   if a["club_id"] != b["club_id"] and abs(a["price_tenths"]-b["price_tenths"]) <= 12
                   and b["avg_fdr"] - a["avg_fdr"] >= .4 and b["next_fdr"] <= 3
                   and a["form"] >= 1 and b["ownership"] >= 1]
    if not comparisons:
        raise ValueError("No verified like-for-like BUY / HOLD case this week")
    buy, hold = max(comparisons, key=lambda p: (round(p[1]["avg_fdr"]-p[0]["avg_fdr"],3),
                                               p[0]["form"]+p[1]["form"],
                                               p[1]["ownership"], -p[0]["id"], -p[1]["id"]))
    rows = [dict(buy, verdict="BUY", why="Consider as a new transfer for the easier five-week run."),
            dict(hold, verdict="HOLD", why="If already owned, keep for the verified next fixture.")]
    caption = (f"{updated_label(KEY)} • GW{gw} BUY vs HOLD\n\n"
               f"{buy['name']} has the easier five-week run ({buy['avg_fdr']:.1f} vs {hold['avg_fdr']:.1f}). "
               f"If you already own {hold['name']}, {hold['fixture']} makes a hold reasonable. "
               "Check team news before the deadline. FDR is fixture difficulty, not a points prediction.\n\n"
               "#FPL #FPLTransfers #FantasyPremierLeague")
    return {"gameweek": gw, "rows": rows, "checked_at": snapshot.fetched_at.astimezone(timezone.utc).isoformat(),
            "caption": caption, "weeks": weeks}
