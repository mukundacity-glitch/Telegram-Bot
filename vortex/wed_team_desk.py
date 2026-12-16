"""Wednesday #17: current rotating club, its recent scorelines and positional options."""
from pathlib import Path
from math import isfinite

import requests
from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .graphic_numbers import updated_label

NUMBER = updated_label("wed-team-desk")
from .comparison_board import contain
from .extra_posts import _best_team, _next_fixtures
from .matchup import _media
from .mini_league_graphic import SIZE, _font, _official_portrait


def build(snapshot, now):
    upcoming = _next_fixtures(snapshot)
    subject = _best_team(snapshot, upcoming, now)
    club = subject["team_id"]
    # The same club can play twice. Always feature its first confirmed match.
    matches = snapshot.fixtures_for_gameweek({"team": club})
    opp, venue, fdr, opponent_code = matches[0]
    if not opponent_code or opp == "TBD" or fdr not in range(1, 6):
        raise ValueError("Missing verified next fixture")
    history = subject["history"]
    if not history or any(not r["kickoff"] or r["opponent"] == "TBD" or
                          min(r["gf"], r["ga"]) < 0 for r in history):
        raise ValueError("Missing verified recent scorelines")
    featured = []
    for element, pos in [(2, "DEF"), (3, "MID"), (4, "FWD")]:
        options = []
        for p in snapshot.players:
            if (p.get("team") != club or p.get("element_type") != element
                    or p.get("status") != "a" or not snapshot.photo_code(p)
                    or not p.get("web_name") or type(p.get("id")) != int
                    or type(p.get("minutes")) != int or p["minutes"] <= 0
                    or type(p.get("now_cost")) != int or p["now_cost"] <= 0):
                continue
            try:
                own, form = float(p["selected_by_percent"]), float(p["form"])
            except (ValueError, KeyError, TypeError):
                continue
            if not (0 <= own <= 100 and isfinite(form)):
                continue
            options.append((-own, p["id"], p, form))
        if not options:
            raise ValueError(f"No verified available {pos} for {subject['team']}")
        _, pid, p, form = min(options, key=lambda x: x[:2])
        featured.append(dict(id=pid, name=snapshot.name(p), code=snapshot.photo_code(p),
                             position=pos, minutes=p["minutes"], price=snapshot.price(p), form=form))
    gw = snapshot.gameweek()
    facts = dict(gameweek=gw, team=subject["team"], short=subject["short"], club_code=subject["code"],
                 opponent=opp, opponent_code=opponent_code, venue=venue, fdr=fdr, players=featured,
                 history=[{k: r[k] for k in ("opponent", "venue", "gf", "ga")} for r in history])
    return dict(title="Team Decision Desk", facts=facts,
                caption=(f"{subject['team']} face {opp} ({venue}) in GW{gw}. Across their last "
                         f"{len(history)} league matches: {subject['gf_total']} scored, "
                         f"{subject['ga_total']} conceded. Which position would you invest in? "
                         "Follow FPL VORTEX on X for the next club breakdown. #FPL #FantasyPL #PremierLeague"))


def render(board, snapshot, path, *, session=None):
    f = board["facts"]
    verify_exact_master()
    with Image.open(MASTER) as m:
        canvas = m.convert("RGB").resize(SIZE, Image.Resampling.LANCZOS)
    d = ImageDraw.Draw(canvas)
    white, cyan, mint, muted = "#F6FAFF", "#79E7FF", "#64E89D", "#BDD0E7"
    def panel(box):
        d.rounded_rectangle(box, 46, fill="#101E3B", outline="#355A7A", width=6)
    def label(val, box, size, color=white):
        v = str(val)
        l,t,r,b = box
        while size > 42 and d.textlength(v,font=_font(size)) > r-l-16:
            size -= 3
        if d.textlength(v,font=_font(size)) > r-l-16:
            raise ValueError("Verified label exceeds desk capacity")
        d.text(((l+r)//2,(t+b)//2), v, font=_font(size), fill=color, anchor="mm")
    def paint(client):
        cache = {}
        def crest(code, box):
            im = _media(client, code, "crest", cache)
            if im is None or not im.getbbox():
                raise ValueError("Missing official club crest")
            contain(canvas, im, box, crop_alpha=True)
        panel((1600,22,6080,550))
        label("TEAM DECISION DESK",(1620,25,6060,344),235)
        label(f"{NUMBER}  •  GW{f['gameweek']}  •  ATTACK / DEFENCE / FPL OPTIONS",(1620,345,6060,527),105,cyan)
        panel((185,610,7495,1110))
        crest(f["club_code"], (266,649,398,414))
        crest(f["opponent_code"], (6940,659,400,397))
        label(f['team'].upper(),(730,650,3700,1070),224)
        fixture = f"{f['opponent']} ({f['venue']})  •  FDR {f['fdr']}"
        label("NEXT  "+fixture,(3780,660,6810,1060),154,cyan)
        hist = f["history"]
        scale = max(3, max(max(r["gf"], r["ga"]) for r in hist))
        for x, field, title, color in [(185,"gf","ATTACK  /  GOALS FOR",mint),(3880,"ga","DEFENCE  /  GOALS AGAINST",cyan)]:
            panel((x,1180,x+3600,2470))
            label(title,(x+60,1210,x+3540,1415),133,color)
            label(f"LAST {len(hist)} COMPLETED LEAGUE MATCHES",(x+90,1430,x+3510,1540),75,muted)
            baseline, height = 2150, 485
            d.line((x+110,baseline,x+3490,baseline), fill=muted,width=6)
            step=3370/len(hist)
            for i,row in enumerate(hist):
                cx=int(x+115+step*(i+.5))
                y=round(baseline-height*row[field]/scale)
                bar=min(110,int(step*.35))
                if y < baseline:
                    d.rounded_rectangle((cx-bar,y,cx+bar,baseline),radius=14,fill=color)
                label(row[field],(cx-bar,y-114,cx+bar,y-4),88)
                label(row["opponent"],(cx-int(step/2),2174,cx+int(step/2),2308),96)
                label(row["venue"],(cx-110,2313,cx+110,2430),77,muted)
        for i,p in enumerate(f["players"]):
            x=185+2460*i
            panel((x,2540,x+2385,3540))
            portrait=_official_portrait(client,p["code"])
            if portrait is None or not portrait.getbbox():
                raise ValueError(f"Missing official portrait: {p['name']}")
            contain(canvas,portrait,(x+40,2690,775,800),crop_alpha=True)
            label(p["position"]+"  /  "+f["short"],(x+825,2600,x+2315,2760),94,cyan)
            label(p["name"],(x+800,2750,x+2330,2995),153)
            label(f"{p['price']}  •  FORM {p['form']:.1f}",(x+800,3020,x+2330,3200),101)
            label(f"{p['minutes']:,} SEASON MINS",(x+810,3210,x+2320,3360),92,muted)
            label(fixture,(x+810,3365,x+2320,3510),87,muted)
        panel((185,3590,7495,3905))
        gf=sum(r["gf"] for r in hist)
        ga=sum(r["ga"] for r in hist)
        label(f"MONITOR  /  {f['short']} LAST {len(hist)}:  {gf} SCORED  •  {ga} CONCEDED  /  NEXT FDR {f['fdr']}",
              (235,3610,7445,3880),133)
    if session is None:
        with requests.Session() as client:
            paint(client)
    else:
        paint(session)
    approved_social_footer(canvas)
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    meta=PngInfo()
    meta.add_text("vortex_graphic_number",NUMBER)
    canvas.save(path,"PNG",compress_level=8,pnginfo=meta)
    if path.stat().st_size>8_000_000:
        canvas.quantize(256).save(path,"PNG",optimize=True,pnginfo=meta)
    if path.stat().st_size>8_000_000:
        raise ValueError("Original exceeds delivery limit")
    return path
