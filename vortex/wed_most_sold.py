"""Wednesday #16: official selling activity, not a recommendation to sell."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from math import isfinite
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont
from PIL.PngImagePlugin import PngInfo

from .afternoon_rotation import POSITIONS, TRANSFER_COUNTS
from .graphic_numbers import updated_label

NUMBER = updated_label("wed-most-sold")
from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .comparison_board import contain
from .matchup import _media
from .mini_league_graphic import _official_portrait, FONT

TITLE = "Most Sold • Hold or Sell"
VERDICTS = {"BUY": ("#64E89D", "#111111"), "HOLD": ("#FFD45C", "#111111"), "SELL": ("#C52A48", "#FFFFFF")}
# MY-FPL-DATA 99bbd54 • design_system/premium_4k/tokens.json
FDR = {1: ("#257D5A", "#FFFFFF"), 2: ("#00FF86", "#000000"),
       3: ("#EBEBE4", "#000000"), 4: ("#FF005A", "#FFFFFF"),
       5: ("#861D46", "#FFFFFF"), None: ("#344667", "#FFFFFF")}


def build(snapshot, now):
    gw = snapshot.gameweek()
    weeks = sorted({e["id"] for e in snapshot.events if gw <= e["id"] < gw+5})
    if weeks != list(range(gw, min(38,gw+4)+1)) or not snapshot.fixtures:
        raise ValueError("Missing gameweek or fixture schedule for Most Sold")
    rows = []
    for pos, quota in enumerate(TRANSFER_COUNTS, 1):
        pool = [p for p in snapshot.players if p.get("element_type")==pos]
        if any(type(p.get("transfers_out_event")) is not int or p["transfers_out_event"]<0 for p in pool):
            raise ValueError("Incomplete official transfer-out counts")
        eligible = sorted((p for p in pool if p["transfers_out_event"]>0),key=lambda p:(-p["transfers_out_event"],p["id"]))
        if len(eligible)<quota:
            raise ValueError("Not enough verified sales to fill each position")
        for p in eligible[:quota]:
            ownership = float(p["selected_by_percent"])
            if (not isfinite(ownership) or not 0 <= ownership <= 100 or not p.get("web_name")
                or not snapshot.photo_code(p) or not snapshot.team_code(p) or not p.get("status")
                or type(p.get("now_cost")) is not int or p["now_cost"]<=0
                or type(p.get("transfers_in_event")) is not int or p["transfers_in_event"]<0):
                raise ValueError("Incomplete official data for a ranked player")
            # Same conservative SELL condition as afternoon_rotation.transfer_board.
            verdict = "SELL" if p["status"] in ("i","u","s") and p.get("chance_of_playing_next_round")==0 else "HOLD"
            fixtures = [[list(match[:3]) for match in snapshot.fixtures_for_gameweek(p,w)] for w in weeks]
            rows.append(dict(id=p["id"], pos=pos,name=p["web_name"], club=snapshot.team(p),
                             team_code=snapshot.team_code(p),photo_code=snapshot.photo_code(p),price=p["now_cost"],
                             ownership=ownership,in_count=p["transfers_in_event"],out_count=p["transfers_out_event"],
                             verdict=verdict,fixtures=fixtures))
    lead=max(rows,key=lambda r:r["out_count"])
    caption=(f"{NUMBER} • GW{gw} | {TITLE}\n{lead['name']} has been sold by {lead['out_count']:,} managers. "
             "Check the fixtures before following the crowd. Follow @FPLVORTEXM on X for more.\n"
             "#FPL #FPLTransfers #FantasyPremierLeague")
    return {"title":TITLE,"caption":caption,"facts":{"gameweek":gw,"weeks":weeks,"rows":rows}}


@lru_cache(maxsize=128)
def _font(n):
    return ImageFont.truetype(FONT,n)


def _asset(key):
    kind, code = key
    with requests.Session() as client:
        im = _official_portrait(client,code) if kind=="photo" else _media(client,code,"crest",{})
    if im is None or not im.getbbox():
        raise ValueError(f"Missing official {kind}: {code}")
    return key, im


def render(board, snapshot, path):
    verify_exact_master()
    facts=board["facts"]; rows=facts["rows"]; weeks=facts["weeks"]
    assets={("photo",r["photo_code"]) for r in rows}|{("crest",r["team_code"]) for r in rows}
    with ThreadPoolExecutor(max_workers=8) as workers:
        media=dict(workers.map(_asset,sorted(assets)))
    with Image.open(MASTER) as master:
        im=master.convert("RGB").resize((7680,4320),Image.Resampling.LANCZOS)
    d=ImageDraw.Draw(im)
    def label(string,x,y,w,h,fs,color="#FFFFFF",left=False):
        string=str(string)
        while fs>18 and d.textlength(string,font=_font(fs))>w-18: fs-=2
        d.text((x+9 if left else x+w/2,y+h/2),string,font=_font(fs),fill=color,anchor="lm" if left else "mm")
    d.rounded_rectangle((1530,34,6150,542),radius=62,fill="#101D39")
    label(TITLE.upper(),1550,36,4580,316,243)
    label(f"{NUMBER}   •   GAMEWEEK {facts['gameweek']}   •   TRANSFER WATCH",1560,335,4560,175,112,"#7EE9F5")
    x=[110,2020,2610,3210,3960,4680,5310,7580]
    fy=578
    def cells(vals,y,h,size,shade):
        for i,txt in enumerate(vals):
            label(txt,x[i],y,x[i+1]-x[i],h,size,shade)
    for pos,title in enumerate(POSITIONS,1):
        d.rectangle((110,fy,7580,fy+89),fill="#11465E")
        cells([title,"PRICE","OWN %","OUT","IN","VERDICT","NEXT FIXTURES  •  GW "+" / ".join(map(str,weeks))],fy,89,68,"#C8FAFF")
        fy+=91
        for j,r in enumerate(v for v in rows if v["pos"]==pos):
            h=184
            d.rectangle((110,fy,7580,fy+h-3),fill="#101E39" if j%2==0 else "#192C49")
            contain(im,media["photo",r["photo_code"]],(125,fy+4,180,h-9),bottom=True,crop_alpha=True)
            contain(im,media["crest",r["team_code"]],(309,fy+20,124,h-40),crop_alpha=True)
            label(r["name"],453,fy,1540,h,97,left=True)
            for i,v in enumerate((f"£{r['price']/10:.1f}m",f"{r['ownership']:g}%",f"{r['out_count']:,}",f"{r['in_count']:,}"),1):
                label(v,x[i],fy,x[i+1]-x[i],h,90)
            bg,fg=VERDICTS[r["verdict"]]
            d.rounded_rectangle((x[5]+42,fy+30,x[6]-42,fy+h-30),radius=32,fill=bg)
            label(r["verdict"],x[5],fy,x[6]-x[5],h,85,fg)
            cw=(x[7]-x[6])/len(weeks)
            for k,week in enumerate(r["fixtures"]):
                for n,(opp,venue,difficulty) in enumerate(week or [(None,None,None)]):
                    xx=x[6]+k*cw; sh=(h-18)/max(1,len(week)); yy=fy+8+n*sh
                    bg,fg=FDR[difficulty]
                    d.rounded_rectangle((xx+5,yy+2,xx+cw-5,yy+sh-2),radius=13,fill=bg)
                    label(f"{opp} ({venue})" if opp else "—",xx,yy,cw,sh,min(72,int(sh*.8)),fg)
            fy+=h
        fy+=10
    label("Official FPL data   •   H = home / A = away   •   SELL = ruled out; sales alone do not determine a verdict",110,fy,7470,165,77,"#E3F4FF")
    approved_social_footer(im)
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    meta=PngInfo(); meta.add_text("vortex_graphic_number",NUMBER)
    im.save(path,format="PNG",compress_level=6,pnginfo=meta)
    if path.stat().st_size>8_000_000:
        im.quantize(colors=256,method=Image.Quantize.FASTOCTREE,dither=Image.Dither.NONE).save(path,format="PNG",compress_level=9,pnginfo=meta)
    if path.stat().st_size>8_000_000:
        raise ValueError("8K graphic exceeds delivery limit")
    return path
