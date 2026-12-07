"""Wednesday #15: rank the upcoming official Premier League fixture runs."""
from pathlib import Path
import requests
from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .graphic_numbers import updated_label

NUMBER = updated_label("wed-fixture-guide")
from .comparison_board import contain
from .matchup import _media
from .mini_league_graphic import _official_portrait
from .rotation_u8 import SIZE, _font
from .rotation_planner import FDR

PALETTE = {"BUY": ("#64E89D", "#111111"), "HOLD": ("#FFD45C", "#111111"),
           "SELL": ("#C52A48", "#FFFFFF")}


def build(snapshot, now):
    gw = snapshot.gameweek()
    weeks = sorted({e["id"] for e in snapshot.events if gw <= e["id"] < gw+6})
    if not gw or not weeks:
        raise ValueError("No open gameweek")
    clubs = []
    for team_id, team in snapshot.teams.items():
        grouped = [snapshot.fixtures_for_gameweek({"team": team_id}, week) for week in weeks]
        games = [m for group in grouped for m in group]
        if not games:
            continue
        if any(m[2] not in FDR or m[0] == "TBD" for m in games):
            raise ValueError("Official fixture information incomplete")
        pool = [p for p in snapshot.players if p.get("team") == team_id and p.get("code")
                and p.get("element_type") in (1, 2, 3, 4)]
        if not pool:
            raise ValueError("Official player data missing")
        p = max(pool, key=lambda a: (a.get("status") == "a", float(a.get("form") or 0),
                                    a.get("total_points") or 0, -a["id"]))
        mean = sum(m[2] for m in games)/len(games)
        form = float(p.get("form") or 0)
        verdict = "HOLD"
        if mean <= 3 and p.get("status") == "a" and form >= 4 and p.get("minutes", 0) >= 180:
            verdict = "BUY"
        elif mean > 3 and p.get("status") in ("i", "u") and p.get("chance_of_playing_next_round") == 0:
            verdict = "SELL"
        clubs.append((mean, {"name": team["name"], "crest": team["code"],
                      "player": snapshot.name(p), "photo": p["code"], "points": p["total_points"],
                      "form": form, "avg": round(mean, 2), "homes": sum(m[1]=="H" for m in games),
                      "count": len(games), "weeks": [[[o,v,d] for o,v,d,_ in group] for group in grouped],
                      "verdict": verdict}))
    clubs.sort(key=lambda t: (t[0], -t[1]["homes"], t[1]["name"]))
    if len(clubs) < 6:
        raise ValueError("Need at least six distinct clubs")
    easy = [t[1] for t in clubs[:3]]
    tough = [t[1] for t in reversed(clubs[-3:])]
    title = f"FPL Gameweek {gw} Fixture Guide"
    caption = (f"{NUMBER} · {title}\n{easy[0]['name']} have the easiest run on average "
               f"({easy[0]['avg']:.2f} FDR); {tough[0]['name']} have the toughest "
               f"({tough[0]['avg']:.2f}). Check each home and away fixture before using a transfer. "
               "Follow FPL Vortex on X for the next guide. #FPL #FantasyPremierLeague #FixtureGuide")
    return {"title": title, "caption": caption, "facts": {"weeks": weeks, "easy": easy, "tough": tough}}


def render(board, snapshot, path):
    verify_exact_master()
    with Image.open(MASTER) as original:
        canvas = original.convert("RGB").resize(SIZE, Image.Resampling.LANCZOS)
    d = ImageDraw.Draw(canvas)
    facts = board["facts"]
    def label(x,y,width,s,size,fill="#FFFFFF"):
        while size > 32 and d.textlength(s, font=_font(size)) > width:
            size -= 4
        d.text((x,y), s, font=_font(size), fill=fill, anchor="lt")
    def panel(box,color):
        d.rounded_rectangle(box, radius=34, fill=color)
    panel((1580,25,6100,548),"#0A1634")
    label(1710,85,4280,board["title"].upper(),200)
    weeks = facts["weeks"]
    label(1710,350,4280,f'{NUMBER}   •   GW{weeks[0]}–{weeks[-1]}   •   WHO TO TARGET / WHO TO WATCH',88,"#75E6F7")
    cache = {}
    with requests.Session() as client:
        for col,(heading,rows,tint) in enumerate((
                ("BEST FIXTURES  /  TARGETS",facts["easy"],"#64E89D"),
                ("TOUGH RUNS  /  CAUTION",facts["tough"],"#FF9AA8"))):
            x = 170 + col*3700
            panel((x,630,x+3630,886),"#102547")
            label(x+72,700,3450,heading,134,tint)
            for j,r in enumerate(rows):
                y = 920 + j*865
                panel((x,y,x+3630,y+835),"#122543")
                crest = _media(client,r["crest"],"crest",cache)
                photo = _official_portrait(client,r["photo"])
                if crest is None or photo is None:
                    raise ValueError(f"Missing official artwork: {r['name']} / {r['player']}")
                contain(canvas,crest,(x+45,y+36,248,277),crop_alpha=True)
                contain(canvas,photo,(x+3000,y+20,510,425),crop_alpha=True)
                label(x+335,y+40,2430,r["name"].upper(),144)
                label(x+335,y+220,2460,f'{r["player"]}  •  Form {r["form"]:.1f}  •  {r["points"]} pts',102)
                verdict = r["verdict"]
                bg,ink = PALETTE[verdict]
                panel((x+50,y+350,x+500,y+485),bg)
                label(x+105,y+370,345,verdict,95,ink)
                label(x+555,y+367,2290,f'Avg FDR {r["avg"]:.2f}  •  {r["homes"]} home / {r["count"]} fixtures',90,"#BFE3EE")
                for i,(week,group) in enumerate(zip(weeks,r["weeks"])):
                    cx = x+50+i*590
                    label(cx+15,y+506,560,f"GW{week}",60,"#B7CADC")
                    cells = group or [("—","",None)]
                    for k,(opp,venue,fdr) in enumerate(cells):
                        h = 209//len(cells)
                        top = y+590+k*h
                        bg,ink = FDR[fdr] if fdr is not None else ("#263B51","#A9BECF")
                        d.rounded_rectangle((cx,top,cx+568,top+h-4),radius=min(30,h//4),fill=bg)
                        label(cx+24,top+max(2,h//7),512,f"{opp} ({venue})" if venue else "—",
                              min(110,max(30,int(h*.67))),ink)
    panel((170,3540,7500,3908),"#102547")
    label(260,3632,7040,f'FIXTURE EDGE   {facts["easy"][0]["name"]}   /   TOUGHEST RUN   {facts["tough"][0]["name"]}',128)
    approved_social_footer(canvas)
    path = Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    meta = PngInfo()
    meta.add_text("vortex_graphic_number",NUMBER)
    canvas.save(path,"PNG",compress_level=7,pnginfo=meta)
    if path.stat().st_size > 8_000_000:
        canvas.quantize(256, method=Image.Quantize.MEDIANCUT).save(path,"PNG",optimize=True,pnginfo=meta)
    if path.stat().st_size > 8_000_000:
        raise ValueError("8K graphic exceeds delivery limit")
    return path
