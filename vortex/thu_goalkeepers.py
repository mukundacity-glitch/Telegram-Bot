"""Thursday #20: starting keepers' fixture runs, using official FPL records."""
from pathlib import Path
import requests
from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .graphic_numbers import updated_label

NUMBER = updated_label("thu-goalkeepers")
from .comparison_board import contain
from .matchup import _media
from .mini_league_graphic import _official_portrait
from .rotation_u8 import SIZE, _font
from .rotation_planner import FDR


def build(snapshot, now):
    gw = snapshot.gameweek()
    weeks = sorted({e["id"] for e in snapshot.events if gw and gw <= e["id"] < gw+7})
    if not weeks:
        raise ValueError("No upcoming FPL event")
    ranked = []
    for club, team in snapshot.teams.items():
        keepers = [p for p in snapshot.players if p.get("element_type") == 1 and p.get("team") == club]
        if not keepers:
            continue
        p = max(keepers, key=lambda k: (k.get("starts") or 0, k.get("minutes") or 0, -k["id"]))
        if (p.get("status") != "a" or p.get("chance_of_playing_next_round") not in (100, None)
            or not p.get("code") or not team.get("code") or not p.get("now_cost")
            or not p.get("starts") or not p.get("minutes")
            or int(p["starts"])*2 < sum(k.get("starts") or 0 for k in keepers)
            or any(p.get(key) is None for key in ("saves", "clean_sheets"))):
            continue
        groups = [[[o,v,d] for o,v,d,_ in snapshot.fixtures_for_gameweek(p,w)] for w in weeks]
        games = [g for group in groups for g in group]
        if not games or any(g[2] not in FDR or g[0] == "TBD" for g in games):
            continue
        avg = sum(g[2] for g in games)/len(games)
        ranked.append((avg, -int(p["clean_sheets"]), -int(p["saves"]), p["id"], {
            "name": snapshot.name(p), "club": team["name"], "crest": team["code"], "photo": p["code"],
            "cost": int(p["now_cost"]), "saves": int(p["saves"]), "cs": int(p["clean_sheets"]),
            "avg": round(avg,2), "weeks": groups}))
    rows = [r[-1] for r in sorted(ranked)[:4]]
    if len(rows) != 4:
        raise ValueError("Not enough available, established starting goalkeepers with verified stats")
    title = "Goalkeeper Fixture Difficulty"
    first = rows[0]
    caption = (f"{NUMBER} · {title}\nShopping for a keeper? {first['name']} starts at £{first['cost']/10:.1f}m "
               f"with a {first['avg']:.2f} average fixture difficulty across the GW{weeks[0]}–{weeks[-1]} window. "
               "Compare four starters' saves, clean sheets and opponents before you spend a transfer. "
               "Follow FPL Vortex on X for the next shortlist. #FPL #FantasyPremierLeague #FPLGoalkeepers")
    return {"title":title, "caption":caption, "facts":{"weeks":weeks,"rows":rows}}


def render(board, snapshot, path):
    verify_exact_master()
    with Image.open(MASTER) as src:
        canvas = src.convert("RGB").resize(SIZE, Image.Resampling.LANCZOS)
    d = ImageDraw.Draw(canvas)
    def panel(box, color):
        d.rounded_rectangle(box, radius=32, fill=color)
    def label(x,y,width,s,size,fill="#FFFFFF"):
        while size>32 and d.textlength(s,font=_font(size))>width:
            size -= 4
        d.text((x,y),s,font=_font(size),fill=fill,anchor="lt")
    weeks = board["facts"]["weeks"]
    panel((1580,25,6100,548),"#0A1634")
    label(1720,93,4230,board["title"].upper(),200)
    label(1720,360,4230,f"{NUMBER}   •   STARTING KEEPERS   /   GW{weeks[0]}–{weeks[-1]}",95,"#75E6F7")
    left, span = 2300, 5140//len(weeks)
    label(250,725,1970,"KEEPER   /   SEASON STATS",99,"#75E6F7")
    for i,w in enumerate(weeks):
        label(left+span*i+65,720,span-80,f"GW{w}",115)
    with requests.Session() as client:
        cache = {}
        for j,r in enumerate(board["facts"]["rows"]):
            y = 905+j*675
            panel((160,y,7520,y+650),"#102440")
            crest = _media(client,r["crest"],"crest",cache)
            photo = _official_portrait(client,r["photo"])
            if crest is None or photo is None:
                raise ValueError(f"Missing official artwork: {r['name']}")
            contain(canvas,photo,(205,y+65,485,512),crop_alpha=True)
            contain(canvas,crest,(695,y+45,165,155),crop_alpha=True)
            label(900,y+70,1340,r["club"].upper(),85,"#92D7EB")
            label(715,y+216,1510,r["name"],153)
            label(715,y+398,1540,f'£{r["cost"]/10:.1f}m  •  Avg FDR {r["avg"]:.2f}',95)
            label(715,y+525,1530,f'{r["cs"]} clean sheets  •  {r["saves"]} saves',78,"#CADEF1")
            for i,group in enumerate(r["weeks"]):
                cells = group or [[None,None,None]]
                h = 570//len(cells)
                for k,(o,v,fdr) in enumerate(cells):
                    x,t = left+i*span,y+40+k*h
                    bg,ink = FDR[fdr] if fdr is not None else ("#22374E","#AFC1CE")
                    panel((x,t,x+span-18,t+h-10),bg)
                    label(x+35,t+h*.15,span-78,f"{o} ({v})" if o else "—",min(137,h//3),ink)
                    if fdr:
                        label(x+35,t+h*.60,span-76,f"FDR {fdr}",min(91,h//4),ink)
    label(250,3700,7150,"Lower FDR = easier   •   H: home   /   A: away   •   Blank: no scheduled fixture",100)
    approved_social_footer(canvas)
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    meta=PngInfo()
    meta.add_text("vortex_graphic_number",NUMBER)
    canvas.save(path,"PNG",compress_level=7,pnginfo=meta)
    if path.stat().st_size>8_000_000:
        canvas.quantize(256,method=Image.Quantize.MEDIANCUT).save(path,"PNG",optimize=True,pnginfo=meta)
    if path.stat().st_size>8_000_000:
        raise ValueError("8K graphic exceeds delivery limit")
    return path
