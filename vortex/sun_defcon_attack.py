"""Compare official season-to-date defender action volume and attacking involvement."""
from math import ceil, isfinite
from pathlib import Path
from statistics import median

from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .graphic_numbers import updated_label

NUMBER = updated_label("sun-defcon-attack")
from .comparison_board import contain
from .wed_most_sold import _asset, _font

TITLE = "DEFCON vs Attacking Threat"


def _num(player, key):
    try:
        n = float(player[key])
    except (KeyError, ValueError, TypeError) as exc:
        raise ValueError(f"Missing official {key}") from exc
    if not isfinite(n) or n < 0:
        raise ValueError(f"Invalid official {key}")
    return n


def build(snapshot, now):
    defenders = [p for p in snapshot.players if p.get("element_type") == 2 and _num(p, "minutes") >= 300]
    pool = sorted(defenders, key=lambda p: (-_num(p, "total_points"), -_num(p, "minutes"), p["id"]))[:24]
    if len(pool) < 3:
        raise ValueError("Not enough defenders with 300+ minutes")
    rows = []
    for p in pool:
        m = _num(p, "minutes")
        actions = _num(p, "defensive_contribution")
        xgi = _num(p, "expected_goals") + _num(p, "expected_assists")
        if not p.get("web_name") or not snapshot.team_code(p) or not snapshot.photo_code(p):
            raise ValueError("Missing official defender identity")
        rows.append(dict(id=p["id"], name=p["web_name"], club=snapshot.team(p), crest=snapshot.team_code(p),
                         photo=snapshot.photo_code(p), minutes=int(m), points=p["total_points"],
                         actions=actions, xgi=xgi, dc90=90*actions/m, xgi90=90*xgi/m))
    def ranks(k):
        return {r["id"]:sum(s[k]<r[k] for s in rows) for r in rows}
    a,b=ranks("dc90"),ranks("xgi90")
    attack=max(rows,key=lambda r:r["xgi90"])
    defence=max(rows,key=lambda r:r["dc90"])
    balance=max(rows,key=lambda r:(min(a[r["id"]],b[r["id"]]),a[r["id"]]+b[r["id"]]))
    cap=(f"{NUMBER} | {TITLE}\n{attack['name']} leads this group for attacking involvement "
         f"({attack['xgi90']:.2f} xGI/90); {defence['name']} sets the defensive pace "
         f"({defence['dc90']:.1f} actions/90). Which profile fits your back line? "
         "Follow @FPLVORTEXM on X. #FPL #FPLDefenders #FantasyPremierLeague")
    return dict(title=TITLE,caption=cap,facts=dict(gameweek=snapshot.gameweek(),rows=rows,
                attack=attack["id"],balance=balance["id"],defence=defence["id"],
                as_of=now.date().isoformat(),source="https://fantasy.premierleague.com/api/bootstrap-static/"))


def render(board,snapshot,path):
    verify_exact_master()
    with Image.open(MASTER) as master:
        im=master.convert("RGB").resize((7680,4320),Image.Resampling.LANCZOS)
    d=ImageDraw.Draw(im); f=board["facts"]; rows=f["rows"]
    navy="#101E39"; aqua="#69E4E7"; gold="#FFDA7B"; grey="#B7CBDB"
    def t(x,y,s,size,color="white",anchor="lm",maxw=None):
        while maxw and d.textlength(s,font=_font(size))>maxw and size>24: size-=2
        d.text((x,y),s,font=_font(size),fill=color,anchor=anchor)
    def box(rect,fill): d.rounded_rectangle(rect,radius=54,fill=fill)
    box((1510,30,6160,530),navy)
    t(3835,205,"DEFCON vs ATTACKING THREAT",208,anchor="mm",maxw=4500)
    t(3835,402,f"{NUMBER}   /   DEFENDERS   /   SEASON TO DATE   /   {f['as_of']}",88,aqua,"mm")
    box((98,575,4950,3850),navy)
    t(250,785,"Who delivers at both ends?",166,maxw=4550)
    t(250,1010,f"Top {len(rows)} eligible defenders by FPL points  •  300+ minutes",88,grey,maxw=4510)
    x0,x1,y0,y1=720,4610,1320,3250
    xmax=max(4,4*ceil(max(r["dc90"] for r in rows)/3.8))
    ymax=max(.2,ceil(max(r["xgi90"] for r in rows)*1.05*5)/5)
    X=lambda v:x0+v/xmax*(x1-x0)
    Y=lambda v:y1-v/ymax*(y1-y0)
    for i in range(5):
        x=X(xmax*i/4); y=Y(ymax*i/4)
        d.line((x,y0,x,y1),fill="#344963",width=4);d.line((x0,y,x1,y),fill="#344963",width=4)
        t(x,y1+88,f"{xmax*i/4:g}",81,grey,"mm"); t(x0-58,y,f"{ymax*i/4:.2f}",77,grey,"rm")
    t(x0,y0-80,"Attacking involvement  •  xGI / 90",85,aqua)
    t((x0+x1)/2,y1+245,"Defensive contribution actions / 90",92,aqua,"mm")
    mx=X(median(r["dc90"] for r in rows));my=Y(median(r["xgi90"] for r in rows))
    for y in range(y0,y1,62): d.line((mx,y,mx,min(y+32,y1)),fill=gold,width=6)
    for x in range(x0,x1,62): d.line((x,my,min(x+32,x1),my),fill=gold,width=6)
    for r in rows:
        x,y=X(r["dc90"]),Y(r["xgi90"]); d.ellipse((x-30,y-30,x+30,y+30),fill=aqua,outline="#091832",width=6)
    t(250,3710,"Dashed lines: group medians. Actions are not FPL points.",82,grey,maxw=4430)
    cache={}
    for i,(key,title,color) in enumerate((("attack","ATTACK LEADER",aqua),("balance","BEST BALANCE","#9AE6B5"),("defence","DEFCON LEADER",gold))):
        r=next(r for r in rows if r["id"]==f[key]); top=575+i*1100
        box((5020,top,7580,top+1060),navy)
        for kind,code,bounds in (("photo",r["photo"],(5050,top+274,570,740)),("crest",r["crest"],(7310,top+90,182,182))):
            if (kind,code) not in cache: cache[kind,code]=_asset((kind,code))[1]
            contain(im,cache[kind,code],bounds,crop_alpha=True)
        t(5150,top+170,title,111,color)
        t(5690,top+405,r["name"],155,maxw=1760)
        t(5690,top+585,f"{r['club']}   •   {r['minutes']:,} minutes",86,grey,maxw=1710)
        t(5690,top+768,f"{r['dc90']:.1f} actions / 90",105)
        t(5690,top+925,f"{r['xgi90']:.2f} xGI / 90",105)
        # Colored rings connect each insight card to its exact data point.
        x,y=X(r["dc90"]),Y(r["xgi90"]);rad=43+i*11
        d.ellipse((x-rad,y-rad,x+rad,y+rad),outline=color,width=10)
    approved_social_footer(im)
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    meta=PngInfo();meta.add_text("vortex_graphic_number",NUMBER)
    im.save(path,format="PNG",compress_level=6,pnginfo=meta)
    if path.stat().st_size>8_000_000:
        im.quantize(colors=256,method=Image.Quantize.FASTOCTREE,dither=Image.Dither.NONE).save(path,format="PNG",compress_level=9,pnginfo=meta)
    if path.stat().st_size>8_000_000: raise ValueError("8K board exceeds delivery limit")
    return path
