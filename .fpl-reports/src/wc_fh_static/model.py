"""Drive-independent, explicitly labelled FPL fixture-adjusted estimates."""
from __future__ import annotations
import math
from collections import defaultdict
from datetime import datetime, timezone
import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix
from .controls import CHIPS, POSITIONS, selected_squad
from .catalog import build_catalog
from .manual_plans import choose_lineup, finite

BUDGET = 1000  # Benchmark purchase prices in tenths of £m, not a personal budget.
MODEL = "Official FPL ep_next + transparent fixture-adjusted future estimates v1"
POSITION = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}

def deadline(data):
    value = datetime.fromisoformat(str(data["deadline"]).replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("Official deadline needs a timezone.")
    return value

def build_pool(data):
    gw = int(data["next_gameweek"])
    if not 1 <= gw <= 38:
        raise ValueError("Invalid planning Gameweek")
    weeks = list(range(gw, min(39, gw + 6)))
    teams = {int(t["id"]): t for t in data["teams"]}
    if not teams or not data["elements"]:
        raise ValueError("Official player/club data missing")
    games = defaultdict(list)
    seen = set()
    for fixture in data["fixtures"]:
        week = fixture.get("event")
        if week not in weeks or fixture.get("finished"):
            continue
        fid = int(fixture["id"])
        if fid in seen:
            raise ValueError("Duplicate fixture")
        seen.add(fid)
        for side, other in (("h", "a"), ("a", "h")):
            team = int(fixture["team_" + side])
            opponent = int(fixture["team_" + other])
            difficulty = finite(fixture.get("team_" + side + "_difficulty"))
            if team not in teams or opponent not in teams or difficulty is None or not 1 <= difficulty <= 5:
                raise ValueError("Invalid official fixture identity or difficulty")
            games[team, week].append(dict(opponent=teams[opponent]["short_name"],
                                         venue="H" if side == "h" else "A", difficulty=difficulty))
    if any(not any(key[1] == week for key in games) for week in weeks):
        raise ValueError("Official fixtures do not cover the requested horizon.")
    pool = []
    ids = set()
    for p in data["elements"]:
        pid, club, pos = int(p["id"]), int(p["team"]), int(p["element_type"])
        if pid in ids:
            raise ValueError("Duplicate player identity")
        ids.add(pid)
        if club not in teams or pos not in POSITION or int(p["now_cost"]) <= 0:
            raise ValueError("Invalid official player identity or price")
        chance = finite(p.get("chance_of_playing_next_round"))
        status = str(p.get("status") or "unknown")
        ep = finite(p.get("ep_next"))
        form = finite(p.get("form"))
        ppg = finite(p.get("points_per_game"))
        # An explicit zero projection is valid; missing/negative is not.
        known = ep is not None and ep >= 0
        eligible = status == "a" and (chance is None or chance == 100) and known
        score = {}
        factor = lambda fixtures: sum(1 + 0.18 * (3 - f["difficulty"]) for f in fixtures)
        # No double counting next-round availability. Future estimates use historical form
        # and PPG, not the next round's projection repeated six times.
        history = [x for x in (form, ppg) if x is not None and x >= 0]
        baseline = sum(history) / len(history) if history else None
        for week in weeks:
            fixtures = games[club, week]
            if not fixtures:
                score[week] = 0.0
            elif week == gw:
                score[week] = round(ep, 3) if known else None
            else:
                score[week] = round(baseline * factor(fixtures), 3) if baseline is not None else None
        pool.append(dict(id=pid, name=str(p["web_name"]), club=str(teams[club]["short_name"]),
                         club_name=str(teams[club].get("name") or teams[club]["short_name"]),
                         club_id=club, position=POSITION[pos], price_tenths=int(p["now_cost"]),
                         status=status, eligible=eligible, chance=chance, weekly_points=score,
                         fixtures={week: games[club, week] for week in weeks}))
    return weeks, pool

def optimise(pool, weeks):
    """MILP optimizes aggregate XI + captain + weighted squad depth, not the old notebook."""
    candidates = [p for p in pool if p["eligible"] and all(p["weekly_points"][w] is not None for w in weeks)]
    n = len(candidates)
    if n < 15:
        raise ValueError("Insufficient verified eligible players")
    points = np.array([sum(p["weekly_points"][w] for w in weeks) for p in candidates])
    rows = []
    def row(coeff, lower, upper):
        rows.append((coeff, lower, upper))
    for position, count in POSITIONS:
        idx = [i for i,p in enumerate(candidates) if p["position"] == position]
        row({i:1 for i in idx}, count, count)
        lower, upper = {"GK":(1,1), "DEF":(3,5), "MID":(2,5), "FWD":(1,3)}[position]
        row({n+i:1 for i in idx}, lower, upper)
    for club in sorted({p["club_id"] for p in candidates}):
        row({i:1 for i,p in enumerate(candidates) if p["club_id"] == club}, 0, 3)
    row({i:p["price_tenths"] for i,p in enumerate(candidates)}, 0, BUDGET)
    row({n+i:1 for i in range(n)}, 11, 11)
    row({2*n+i:1 for i in range(n)}, 1, 1)
    for i in range(n):
        row({i:1,n+i:-1},0,np.inf)
        row({n+i:1,2*n+i:-1},0,np.inf)
    matrix = lil_matrix((len(rows),3*n))
    for j,(co,_,__) in enumerate(rows):
        for i,v in co.items():
            matrix[j,i] = v
    objective = -np.concatenate((points * (0.12 if len(weeks)>1 else 0.025), points, points))
    result = milp(objective, integrality=np.ones(3*n), bounds=Bounds(0,1),
                  constraints=LinearConstraint(matrix.tocsr(), [row[1] for row in rows], [row[2] for row in rows]),
                  options={"time_limit": 90, "mip_rel_gap": 0.01})
    if result.x is None or result.status != 0:
        raise RuntimeError("Squad optimization did not meet the 1% solver-gap target: " + str(result.message))
    ids = [p["id"] for i,p in enumerate(candidates) if result.x[i] > 0.5]
    if len(ids) != 15:
        raise RuntimeError("Solver did not return 15 players")
    return ids

def make_catalog(data, weeks, pool):
    squads = {chip: optimise(pool, weeks if chip == "Wildcard" else weeks[:1]) for chip in CHIPS}
    rows = [dict(player_id=p["id"], gameweek=w, gameweek_expected_points=p["weekly_points"][w])
            for p in pool for w in weeks if p["weekly_points"][w] is not None]
    catalog = build_catalog(data, rows, squads, budget=BUDGET/10)
    catalog["source"] = MODEL + " | £100m purchase-price benchmark"
    catalog["model_version"] = MODEL
    # Keep per-chip eligibility explicit, including cases where a player's
    # next-round estimate exists but their future historical inputs do not.
    byid = {p["id"]: p for p in pool}
    for player in catalog["players"]:
        raw = byid[player["id"]]
        player["eligible"] = raw["eligible"]
        player["projected_by_chip"] = {
            chip: raw["eligible"] and all(raw["weekly_points"][w] is not None
                 for w in (weeks if chip == "Wildcard" else weeks[:1]))
            for chip in CHIPS
        }
    return catalog

def make_plan(catalog, controls, weeks, pool):
    ids, cost = selected_squad(catalog, controls)
    if cost > BUDGET:
        raise ValueError(f"Selected squad costs £{cost/10:.1f}m; benchmark is £{BUDGET/10:.1f}m.")
    lookup = {p["id"]:p for p in pool}
    players = [lookup[i] for i in ids]
    horizon = weeks if controls["chip"] == "Wildcard" else weeks[:1]
    for p in players:
        if not p["eligible"] or any(p["weekly_points"][w] is None for w in horizon):
            raise ValueError(f"{p['name']} lacks an eligible, complete projection; recheck team news.")
    lineups = [choose_lineup(players, w) for w in horizon]
    return dict(chip=controls["chip"], selection=controls["selection"], cost=cost, players=players,
                weeks=horizon, lineups=lineups, model=MODEL)
