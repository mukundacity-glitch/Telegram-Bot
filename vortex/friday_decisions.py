"""One available player per position, rebuilt from the current FPL snapshot."""
from datetime import timedelta
from math import isfinite

from requests import RequestException
from pathlib import Path

from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .fpl import upcoming_deadline
from .graphic_numbers import updated_label
from .wed_most_sold import FDR, _font

FREE_HIT = "fri-fh-spotlight"
RADAR = "fri-transfer-radar"


def radar_forecasts(snapshot, now, gw):
    """Use the canonical verified edition, or the existing verified fixture feed."""
    from . import my_fpl_data
    from .publication_rules import fetch_verified_xpts
    try:
        edition = my_fpl_data.load(snapshot, now, [gw])
        if edition:
            return {(int(pid), row["fixture_id"]): {**row, "model": edition["model_version"]}
                    for pid, player in edition["players"].items()
                    for row in player["fixtures"]}
        return fetch_verified_xpts(now, snapshot)
    except (RequestException, OSError, ValueError, KeyError, TypeError):
        return {}


def build_radar(snapshot, now, gw, weeks, *, forecast_loader=None):
    if not timedelta(0) <= now - snapshot.fetched_at <= timedelta(minutes=20):
        raise ValueError("Refresh official transfer counts before publication")
    forecast_loader = forecast_loader or radar_forecasts
    forecasts = forecast_loader(snapshot, now, gw)
    pools = []
    for pos, role in enumerate(("GK", "DEF", "MID", "FWD"), 1):
        options = []
        for p in snapshot.players:
            pid, club, cost = p.get("id"), p.get("team"), p.get("now_cost")
            transfers = p.get("transfers_in_event")
            if (type(pid) is not int or p.get("element_type") != pos
                    or p.get("status") != "a" or p.get("chance_of_playing_next_round") not in (None, 100)
                    or not p.get("web_name") or type(cost) is not int or cost <= 0
                    or not p.get("minutes") or club not in snapshot.teams
                    or type(transfers) is not int or transfers < 0):
                continue
            games = [snapshot.fixtures_for_gameweek(p, w) for w in weeks]
            # Optional official FDR may be absent. Keep the real opponent
            # and render its rating as TBD; do not invent difficulty.
            if not games[0]:
                continue
            ids = [f.get("id") for f in snapshot.fixtures if f.get("event") == gw
                   and not f.get("finished") and club in (f.get("team_h"), f.get("team_a"))]
            joined = [forecasts.get((pid, fid), {}) for fid in ids]
            points = None
            if (ids and len(ids) == len(set(ids)) == len(games[0]) and len(joined) == len(ids)
                    and all(r.get("gw") == gw and type(r.get("xpts")) in (int,float)
                            and isfinite(r["xpts"]) and 0 <= r["xpts"] <= 40
                            for r in joined)):
                points = sum(r["xpts"] for r in joined)
            options.append(dict(id=pid, role=role, name=p["web_name"], club=snapshot.team(p),
                                cost=cost/10, points=points, transfers=transfers,
                                games=[[g[:3] for g in week] for week in games]))
        if not options:
            raise ValueError(f"No verified {role} transfer candidates")
        pools.append(options)
    # One method for all four positions; no mixing estimates and popularity.
    # Require complete forecast coverage of the eligible candidate pool.
    projected = all(r["points"] is not None for pool in pools for r in pool)
    if projected:
        rows = [max(pool, key=lambda r: (r["points"], r["transfers"], -r["id"])) for pool in pools]
        lead = max(rows, key=lambda r: (r["points"], r["transfers"], -r["id"]))
        body = (f"Verified next-GW forecasts: {lead['name']} leads these four with "
                f"{lead['points']:.1f} xPts. Check team news before buying.")
        method = "verified-forecast"
    else:
        rows = [max(pool, key=lambda r: (r["transfers"], -r["id"])) for pool in pools]
        rows = [{**r, "points": None} for r in rows]
        lead = max(rows, key=lambda r: (r["transfers"], -r["id"]))
        body = (f"Official FPL snapshot: {lead['name']} has {lead['transfers']:,} transfers in as reported. "
                "Popularity, not an xPts forecast. Check starts and fixtures before buying.")
        method = "official-transfer-trends"
    return dict(title="Transfer radar",
                caption=f"{updated_label(RADAR)} • GW{gw} TRANSFER RADAR\n{body} #FPL #FPLTips #FantasyPremierLeague",
                facts=dict(key=RADAR, weeks=weeks, rows=rows, method=method))


def build_for(key, snapshot, now, *, forecast_loader=None):
    gw = snapshot.gameweek()
    deadline = upcoming_deadline(snapshot)
    if not deadline or now >= deadline or key not in (FREE_HIT, RADAR):
        raise ValueError("No eligible Friday decision window")
    single = key == FREE_HIT
    weeks = list(range(gw, min(39, gw + (1 if single else 3))))
    if not set(weeks) <= {e["id"] for e in snapshot.events}:
        raise ValueError("Incomplete FPL horizon")
    if key == RADAR:
        return build_radar(snapshot, now, gw, weeks, forecast_loader=forecast_loader)
    # Official next-event estimates may still refer to a locked round.
    # When they are not aligned or not available for every position,
    # use one observed FPL metric consistently, not invented projections.
    aligned = any(e["id"] == gw and e.get("is_next") is True for e in snapshot.events)
    pools = []
    for pos, role in enumerate(("GK", "DEF", "MID", "FWD"), 1):
        options = []
        for p in snapshot.players:
            if (p.get("element_type") != pos or p.get("status") != "a"
                    or p.get("chance_of_playing_next_round") not in (None, 100)
                    or not p.get("web_name") or not p.get("now_cost")
                    or not p.get("minutes") or p.get("team") not in snapshot.teams):
                continue
            games = [snapshot.fixtures_for_gameweek(p, w) for w in weeks]
            if not games[0]:
                continue
            metrics = {}
            for field in ("ep_next", "form", "points_per_game", "total_points", "minutes"):
                try:
                    value = float(p.get(field))
                except (ValueError, TypeError):
                    continue
                if isfinite(value):
                    metrics[field] = value
            options.append(dict(id=p["id"], role=role, name=p["web_name"], club=snapshot.team(p),
                                cost=p["now_cost"]/10, metrics=metrics,
                                transfers=p.get("transfers_in_event"),
                                games=[[g[:3] for g in week] for week in games]))
        if not options:
            raise ValueError(f"No official {role} candidates for {key}")
        pools.append(options)
    fields = (("ep_next",) if aligned else ()) + ("form", "points_per_game", "total_points", "minutes")
    field = next((f for f in fields if all(any(f in r["metrics"] for r in pool) for pool in pools)), None)
    if field is None:
        raise ValueError("No common official planning metric")
    labels = {"ep_next": "FPL xPts", "form": "FPL form", "points_per_game": "FPL points/game",
              "total_points": "FPL season points", "minutes": "FPL season minutes"}
    rows = []
    for pool in pools:
        best = max((r for r in pool if field in r["metrics"]), key=lambda r: (r["metrics"][field], -r["id"]))
        rows.append({**{k:v for k,v in best.items() if k != "metrics"}, "points": best["metrics"][field]})
    lead = max(rows, key=lambda r: r["points"])
    metric = labels[field]
    body = (f"{lead['name']} leads these four on {metric} ({lead['points']:.1f}). "
            + ("Official next-GW estimate." if field == "ep_next" else "Observed FPL data, not a next-GW prediction.")
            + " Compare your starting XI and check team news before using Free Hit.")
    return dict(title="Free Hit shortlist", caption=f"{updated_label(key)} • GW{gw} FREE HIT SHORTLIST\n{body} "
                "#FPL #FPLTips #FantasyPremierLeague",
                facts=dict(key=key, weeks=weeks, rows=rows, method=field, metric=metric))


def render(board, snapshot, path):
    verify_exact_master()
    facts = board["facts"]
    key, weeks = facts["key"], facts["weeks"]
    single = key == FREE_HIT
    label = updated_label(key)
    with Image.open(MASTER) as source:
        im = source.convert("RGB").resize((7680,4320), Image.Resampling.LANCZOS)
    d = ImageDraw.Draw(im)
    navy, white, mint = "#0B1932", "#F7FBFF", "#80F2CE"

    def text(x,y,width,value,size,ink=white):
        while size >= 70:
            font = _font(size)
            if d.textlength(value,font=font) <= width:
                d.text((x,y),value,font=font,fill=ink,anchor="mm")
                return
            size -= 4
        raise ValueError("Friday text cannot fit")

    d.rectangle((1480,0,6200,520),fill=navy)
    text(3840,160,4550,board["title"].upper(),245)
    projected = not single and facts.get("method") == "verified-forecast"
    criterion = facts.get("metric", "FPL xPts").upper() if single else "VERIFIED NEXT-GW xPTS" if projected else "FPL SNAPSHOT TRANSFERS IN"
    text(3840,402,4500,f"{label}   /   GW{weeks[0]}   /   LEADERS BY {criterion}",128,mint)
    d.rounded_rectangle((90,550,7590,3920),50,navy)
    for index, r in enumerate(facts["rows"]):
        x, y = 150 + index%2*3720, 610 + index//2*1480
        d.rounded_rectangle((x,y,x+3660,y+1410),55,white)
        text(x+1830,y+145,3450,f"{r['role']}    /    {r['club']}    /    £{r['cost']:.1f}m",160,navy)
        text(x+1830,y+460,3460,r["name"],350,navy)
        score = f"{r['points']:.1f} {facts.get('metric', 'FPL xPts') if single else 'xPts'}" if r["points"] is not None else ""
        if not single:
            score += ("    •    " if score else "") + f"{r['transfers']:,} IN"
        text(x+1830,y+784,3450,score,228,"#116247")
        for j, games in enumerate(r["games"]):
            width = 3480 // len(weeks)
            left = x+90+j*width
            text(left+width/2,y+1010,width-30,f"GW{weeks[j]}",125,navy)
            for k,(opp,side,rating) in enumerate(games or [("BLANK","",None)]):
                cell = width // max(len(games),1)
                a = left+k*cell
                bg,fg = FDR[rating]
                d.rounded_rectangle((a+12,y+1110,a+cell-12,y+1340),32,bg)
                text(a+cell/2,y+1225,cell-55,f"{opp} ({side})  {rating if rating is not None else 'TBD'}" if side else opp,160,fg)
    note = "Compare with your XI before using Free Hit" if single else "Check starts before following transfer volume"
    text(3840,3680,7200,note,154,mint)
    detail = (("Official FPL next-GW estimates" if facts.get("method") == "ep_next" else "Observed FPL planning metric, not a forecast") if single else
              "Verified fixture-joined next-GW estimates" if projected else
              "Official FPL transfer volume only — not a points forecast")
    text(3840,3842,7250,detail+"   /   FDR 1 easy to 5 hard",108)
    approved_social_footer(im)
    meta = PngInfo()
    meta.add_text("vortex_graphic_number",label)
    path = Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    im.save(path,pnginfo=meta)
    return path
