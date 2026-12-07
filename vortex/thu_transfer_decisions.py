"""#22: five editorial transfer decisions sourced from the upcoming official GW."""
from math import isfinite
from pathlib import Path

import requests
from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from .availability_board import _fixture_forecast
from .graphic_numbers import updated_label

NUMBER = updated_label("thu-transfer-decisions")
from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .comparison_board import contain
from .matchup import _media
from .mini_league_graphic import _official_portrait
from .publication_rules import fetch_verified_xpts, five_gw_fixtures
from .rotation_u8 import SIZE, _font
from .rotation_planner import FDR


def _number(value):
    try:
        n = float(value)
        return n if isfinite(n) else None
    except (TypeError, ValueError):
        return None


def build(snapshot, now):
    gw = snapshot.gameweek()
    if not any(e.get("id") == gw and e.get("is_next") for e in snapshot.events):
        raise ValueError("No confirmed next FPL gameweek")
    weeks = list(range(gw, min(gw + 5, 39)))
    try:
        verified = fetch_verified_xpts(now, snapshot)
    except (ValueError, requests.RequestException):
        verified = {}  # Optional feed; official EP and confirmed FDR remain usable.
    pool = []
    for p in snapshot.players:
        pos = {1:"GK", 2:"DEF", 3:"MID", 4:"FWD"}.get(p.get("element_type"))
        cost, own, ep = (_number(p.get(k)) for k in ("now_cost","selected_by_percent","ep_next"))
        minutes, starts = (_number(p.get(k)) for k in ("minutes","starts"))
        team = snapshot.teams.get(p.get("team"), {})
        if (not p.get("id") or not team.get("code") or not p.get("code") or not pos
            or snapshot.name(p) == "Unknown" or not cost or cost <= 0
            or own is None or not 0 <= own <= 100 or ep is None or ep < 0
            or not starts or starts < 3 or not minutes or minutes < 270
            or p.get("status") != "a" or p.get("chance_of_playing_next_round") not in (100,None)):
            continue
        try:
            games = five_gw_fixtures(snapshot,p)  # Official fixture metadata is authoritative.
        except ValueError:
            continue
        if not any(f["gw"]==gw and not f["blank"] for f in games):
            continue
        for f in games:
            prediction = verified.get((p["id"], f["fixture_id"]), {})
            value = prediction.get("xpts")
            if (not f["blank"] and prediction.get("gw")==f["gw"]
                and type(value) in (int,float) and 0 <= value <= 40):
                f["xpts"] = value
        one, five = _fixture_forecast(games,gw)
        diffs = [f["fdr"] for f in games if not f["blank"]]
        pool.append(dict(id=p["id"], name=snapshot.name(p),club=snapshot.team(p),pos=pos,
                         crest=team["code"],photo=p["code"], cost=cost/10, ownership=own,
                         minutes=int(minutes),starts=int(starts),ep=ep,
                         avg=round(sum(diffs)/len(diffs),2),xpts1=one,xpts5=five,
                         weeks=[[f for f in games if f["gw"]==w and not f["blank"]] for w in weeks]))
    def ranking(r):
        return (r["ep"],-r["avg"],r["starts"],r["minutes"],-r["id"])
    # Reserve scarce profiles first to avoid using the only budget/differential
    # candidate as a generic buy. No duplicate players, no fabricated fallback.
    selections = {}
    for tier,action,eligible,order in (
        ("DIFFERENTIAL","BUY",lambda r:r["ownership"]<10,ranking),
        ("VALUE PLAY","BUY",lambda r:r["cost"]<=6.5,lambda r:(r["ep"]/r["cost"],ranking(r))),
        ("PRIORITY","BUY",lambda r:True,ranking),
        ("STRONG BUY","BUY",lambda r:True,ranking),
        ("SMART HOLD","HOLD",lambda r:True,lambda r:(r["starts"],r["minutes"],ranking(r)))):
        choices=[r for r in pool if eligible(r) and r["ep"]>0]
        if not choices:
            raise ValueError("Insufficient verified transfer candidates for "+tier)
        best=max(choices,key=order)
        pool.remove(best)
        selections[tier]=dict(best,tier=tier,action=action)
    rows=[selections[k] for k in ("PRIORITY","STRONG BUY","SMART HOLD","VALUE PLAY","DIFFERENTIAL")]
    model=len(weeks)==5 and all(r["xpts1"] is not None and r["xpts5"] is not None for r in rows)
    for r in rows:
        if not model:
            r["xpts1"]=r["xpts5"]=None
        for group in r["weeks"]:
            for fixture in group:
                fixture.pop("xpts",None)
    title="Availability & Transfer Decisions"
    caption=(f"{NUMBER} · {title} | GW{gw}\n{rows[0]['name']} leads the shortlist; "
             f"{rows[-1]['name']} is the differential at {rows[-1]['ownership']:g}% ownership. "
             "Compare price, minutes and the fixture run before you move. Follow FPL Vortex on X for updates. "
             "#FPL #FantasyPremierLeague #FPLTransfers")
    return {"title":title,"caption":caption,"facts":{"weeks":weeks,"model":model,"rows":rows}}


def render(board,snapshot,path):
    verify_exact_master()
    with Image.open(MASTER) as src:
        canvas=src.convert("RGB").resize(SIZE,Image.Resampling.LANCZOS)
    d=ImageDraw.Draw(canvas)
    def panel(box,color):
        d.rounded_rectangle(box,radius=28,fill=color)
    def label(x,y,width,s,size,color="#FFFFFF"):
        while size>32 and d.textlength(s,font=_font(size))>width:
            size-=4
        d.text((x,y),s,font=_font(size),fill=color,anchor="lt")
    facts=board["facts"]; weeks=facts["weeks"]
    panel((1580,25,6100,548),"#0A1634")
    label(1670,80,4350,board["title"].upper(),190)
    label(1680,345,4250,f"{NUMBER}   •   TRANSFER SHORTLIST   /   GW{weeks[0]}–{weeks[-1]}",100,"#75E6F7")
    left=4120; span=(7510-left)//len(weeks)
    for x,w,s in [(225,1050,"VERDICT"),(1280,1800,"PLAYER   /   SEASON ROLE"),(3120,940,"PROJECTION")]:
        label(x,720,w,s,88,"#75E6F7")
    for i,w in enumerate(weeks):
        label(left+i*span+25,705,span-50,f"GW{w}",100)
    with requests.Session() as client:
        cache={}
        for i,r in enumerate(facts["rows"]):
            y=850+i*550
            panel((160,y,7520,y+527),"#102440")
            label(225,y+75,955,r["tier"],126)
            color,ink=("#FFD45C","#000000") if r["action"]=="HOLD" else ("#64E89D","#000000")
            panel((225,y+270,1050,y+438),color)
            label(280,y+302,718,r["action"],110,ink)
            crest=_media(client,r["crest"],"crest",cache)
            photo=_official_portrait(client,r["photo"])
            if crest is None or photo is None:
                raise ValueError("Missing official artwork: "+r["name"])
            contain(canvas,photo,(1160,y+45,415,437),crop_alpha=True)
            contain(canvas,crest,(1580,y+40,145,145),crop_alpha=True)
            label(1750,y+66,1280,r["club"]+"   /   "+r["pos"],90,"#9CE8ED")
            label(1615,y+183,1440,r["name"],151)
            label(1620,y+350,1450,f'£{r["cost"]:.1f}m   •   {r["ownership"]:g}% owned',84)
            label(1620,y+440,1450,f'{r["starts"]} starts  /  {r["minutes"]:,} mins',64,"#BDCADF")
            label(3110,y+97,940,("xPts 1GW" if facts["model"] else "Official FPL EP"),78,"#9CE8ED")
            label(3110,y+196,940,f'{(r["xpts1"] if facts["model"] else r["ep"]):.1f}',145)
            label(3110,y+384,960,(f'5GW xPts {r["xpts5"]:.1f}' if facts["model"] else f'Avg FDR {r["avg"]:.2f}'),87)
            for j,items in enumerate(r["weeks"]):
                cells=items or [None]; h=475//len(cells)
                for k,f in enumerate(cells):
                    x,t=left+j*span,y+25+k*h
                    bg,ink=FDR[f["fdr"]] if f else ("#24374A","#C2D3E2")
                    panel((x,t,x+span-16,t+h-7),bg)
                    label(x+25,t+h*.13,span-66,f'{f["opponent"]} ({f["venue"]})' if f else "Blank",min(125,h//3),ink)
                    if f:
                        label(x+25,t+h*.60,span-66,f'FDR {f["fdr"]}',min(85,h//4),ink)
    note=("Verified fixture model: next GW and five-GW xPts" if facts["model"] else
          "Official FPL EP = next-GW projected points   •   Average FDR is difficulty, not a points forecast")
    label(250,3700,7180,note+"   •   H: home / A: away",91)
    approved_social_footer(canvas)
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    meta=PngInfo(); meta.add_text("vortex_graphic_number",NUMBER)
    canvas.save(path,"PNG",compress_level=7,pnginfo=meta)
    if path.stat().st_size>8_000_000:
        canvas.quantize(256,method=Image.Quantize.MEDIANCUT).save(path,"PNG",optimize=True,pnginfo=meta)
    if path.stat().st_size>8_000_000:
        raise ValueError("8K graphic exceeds delivery limit")
    return path
