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
            if not games[0] or any(d not in (1,2,3,4,5) or opp == "TBD"
                                   for week in games for opp, _, d, _ in week):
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
        body = (f"Official FPL transfer trends: {lead['name']} has {lead['transfers']:,} transfers in. "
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
    if not any(e["id"] == gw and e.get("is_next") for e in snapshot.events):
        raise ValueError("FPL next-round projections have not rolled forward")
    single = key == FREE_HIT
    weeks = list(range(gw, min(39, gw + (1 if single else 3))))
    if not set(weeks) <= {e["id"] for e in snapshot.events}:
        raise ValueError("Incomplete FPL horizon")
    if key == RADAR:
        return build_radar(snapshot, now, gw, weeks, forecast_loader=forecast_loader)
    rows = []
    for pos, role in enumerate(("GK", "DEF", "MID", "FWD"), 1):
        options = []
        for p in snapshot.players:
            if (p.get("element_type") != pos or p.get("status") != "a"
                    or p.get("chance_of_playing_next_round") not in (None, 100)
                    or not p.get("web_name") or not p.get("now_cost")
                    or not p.get("minutes") or p.get("team") not in snapshot.teams):
                continue
            try:
                points = float(p.get("ep_next"))
            except (ValueError, TypeError):
                continue
            transfers = p.get("transfers_in_event")
            if not isfinite(points) or points <= 0:
                continue
            if not single and (type(transfers) is not int or transfers <= 0):
                continue
            games = [snapshot.fixtures_for_gameweek(p, w) for w in weeks]
            if not games[0] or any(d is None or opp == "TBD"
                                   for week in games for opp, _, d, _ in week):
                continue
            row = dict(role=role, name=p["web_name"], club=snapshot.team(p),
                       cost=p["now_cost"]/10, points=points, transfers=transfers,
                       games=[[g[:3] for g in week] for week in games])
            options.append(((points if single else transfers, points, -p["id"]), row))
        if not options:
            raise ValueError(f"No verified {role} for {key}")
        rows.append(max(options, key=lambda item: item[0])[1])
    title = "Free Hit shortlist" if single else "Transfer radar"
    lead = max(rows, key=lambda r: r["points"] if single else r["transfers"])
    body = (f"{lead['name']} leads these four at {lead['points']:.1f} FPL xPts. "
            "Compare your starting XI before using Free Hit. Check team news first."
            if single else
            f"{lead['name']} has {lead['transfers']:,} transfers in and {lead['points']:.1f} FPL xPts. "
            "Compare fixtures with your current starter before buying.")
    return dict(title=title, caption=f"{updated_label(key)} • GW{gw} {title.upper()}\n{body} "
                "#FPL #FPLTips #FantasyPremierLeague",
                facts=dict(key=key, weeks=weeks, rows=rows))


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
    criterion = "FPL EXPECTED POINTS" if single else "VERIFIED NEXT-GW xPTS" if projected else "GAMEWEEK TRANSFERS IN"
    text(3840,402,4500,f"{label}   /   GW{weeks[0]}   /   LEADERS BY {criterion}",128,mint)
    d.rounded_rectangle((90,550,7590,3920),50,navy)
    for index, r in enumerate(facts["rows"]):
        x, y = 150 + index%2*3720, 610 + index//2*1480
        d.rounded_rectangle((x,y,x+3660,y+1410),55,white)
        text(x+1830,y+145,3450,f"{r['role']}    /    {r['club']}    /    £{r['cost']:.1f}m",160,navy)
        text(x+1830,y+460,3460,r["name"],350,navy)
        score = f"{r['points']:.1f} xPts" if r["points"] is not None else ""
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
                text(a+cell/2,y+1225,cell-55,f"{opp} ({side})  {rating}" if side else opp,160,fg)
    note = "Compare with your XI before using Free Hit" if single else "Check starts before following transfer volume"
    text(3840,3680,7200,note,154,mint)
    detail = ("Available players with minutes and positive FPL next-GW estimates" if single else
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
