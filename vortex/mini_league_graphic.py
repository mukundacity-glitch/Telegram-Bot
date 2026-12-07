"""Native 8K Buy vs Hold on the exact approved FPL VORTEX master."""
from datetime import datetime
from functools import lru_cache
from math import isfinite
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont
from PIL.PngImagePlugin import PngInfo

from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .comparison_board import contain
from .matchup import _image_from_url, _media

SIZE = (7680, 4320)
from .graphic_numbers import updated_label
NUMBER = updated_label("mini-league-buy-hold")
FONT = MASTER.parents[1] / "fonts" / "barlow-condensed" / "BarlowCondensed-Bold.ttf"


@lru_cache(maxsize=48)
def _font(size):
    return ImageFont.truetype(FONT, size)


def _official_portrait(client, code):
    if type(code) is not int or code <= 0:
        return None
    urls = (
        f"https://resources.premierleague.com/premierleague25/photos/players/250x250/{code}.png",
        f"https://resources.premierleague.com/premierleague25/photos/players/110x140/{code}.png",
        f"https://resources.premierleague.com/premierleague/photos/players/250x250/p{code}.png",
        f"https://images.fantasy.premierleague.com/premierleague/photos/players/250x250/p{code}.png",
    )
    return next((im for url in urls if (im := _image_from_url(client, url)) is not None), None)


def _validate(plan):
    checked = datetime.fromisoformat(plan["checked_at"])
    if checked.tzinfo is None or type(plan["gameweek"]) is not int or not 1 <= plan["gameweek"] <= 38:
        raise ValueError("Valid official timestamp and gameweek required")
    rows = plan["rows"]
    if len(rows)!=2 or {r["verdict"] for r in rows}!={"BUY","HOLD"} or len({r["photo_code"] for r in rows})!=2:
        raise ValueError("Two distinct players with complementary decisions required")
    for r in rows:
        for k in ("name","team_name","fixture","concern","why"):
            if not isinstance(r[k],str) or not r[k].strip():
                raise ValueError("Complete verified comparison details required")
        for k in ("price_tenths","team_code","photo_code"):
            if type(r[k]) is not int or r[k] <= 0:
                raise ValueError("Valid official identifiers and price required")
        for k,lo,hi in (("ownership",0,100),("avg_fdr",1,5)):
            v=r[k]
            if type(v) not in (float,int) or not isfinite(v) or not lo <= v <= hi:
                raise ValueError("Invalid official ownership or fixture difficulty")
    return sorted(rows,key=lambda r:r["verdict"])


def render(plan, output, *, session=None):
    """Render authentic assets and the supplied verified comparison; never publish."""
    rows = _validate(plan)
    verify_exact_master()
    with Image.open(MASTER) as m:
        canvas = m.convert("RGB").resize(SIZE,Image.Resampling.LANCZOS)
    d = ImageDraw.Draw(canvas)
    white, muted, cyan = "#f5f8ff","#bccfe5","#76ebff"
    accents = ("#68f5ac","#ffd273")
    fills = ("#103a38","#483520")

    def measure(value, size):
        return d.textlength(value,font=_font(size))
    def label(value, box, size, color=white, *, left=False, floor=61):
        value = " ".join(value.split())
        x0,y0,x1,y1=box
        while size>floor and measure(value,size)>x1-x0-24:
            size-=2
        if measure(value,size)>x1-x0-24:
            raise ValueError("Verified text does not fit comparison")
        face=_font(size)
        xa,ya,xb,yb=d.textbbox((0,0),value,font=face)
        d.text((x0+12 if left else (x0+x1-xa-xb)/2,(y0+y1-ya-yb)/2),value,font=face,fill=color)

    def paragraph(value, box, size, color=white):
        x0,y0,x1,y1=box
        for fs in range(size,61,-2):
            lines = [""]
            for word in value.split():
                trial=f"{lines[-1]} {word}".strip()
                if measure(trial,fs)>x1-x0-28 and lines[-1]:
                    lines.append(word)
                else:
                    lines[-1]=trial
            if len(lines)*int(fs*1.07)>y1-y0:
                continue
            if any(measure(v,fs)>x1-x0-28 for v in lines):
                continue
            step=int(fs*1.07)
            y=y0+(y1-y0-len(lines)*step)//2
            for line in lines:
                label(line,(x0,y,x1,y+step),fs,color)
                y+=step
            return
        raise ValueError("Verified detail too long for comparison box")

    d.rounded_rectangle((1610,18,6070,608),radius=63,fill="#0b1633")
    label("BUY VS HOLD",(1620,15,6060,318),267)
    label(f"DEFENDER DECISION  •  GW{plan['gameweek']}",(1620,320,6060,475),111,cyan)
    d.rounded_rectangle((5485,466,6020,580),radius=52,fill="#193757",outline=cyan,width=5)
    label(NUMBER,(5490,466,6015,580),83)

    cache={}
    def hero(client,i,r):
        x0,x1=(200,2310) if i==0 else (5370,7480)
        accent,tint=accents[i],fills[i]
        d.rounded_rectangle((x0,660,x1,2821),radius=76,fill="#0d1937",outline=accent,width=9)
        d.rounded_rectangle((x0+32,696,x1-32,2588),radius=60,fill="#152b4c")
        d.ellipse((x0+310,860,x1-310,2350),fill=tint,outline=accent,width=7)
        portrait=_official_portrait(client,r["photo_code"])
        crest=_media(client,r["team_code"],"crest",cache)
        if portrait is None or crest is None or not portrait.getbbox() or not crest.getbbox():
            raise ValueError("Official player portrait or club crest missing")
        contain(canvas,portrait,(x0+175,728,x1-x0-350,1550),bottom=True,crop_alpha=True)
        contain(canvas,crest,(x0+69,746,340,345),crop_alpha=True)
        label(r["name"],(x0+70,2319,x1-70,2545),199)
        label(r["team_name"],(x0+70,2568,x1-70,2778),116,accent)
    def media(client):
        for i,r in enumerate(rows):
            hero(client,i,r)
    if session is None:
        with requests.Session() as client:
            media(client)
    else:
        media(session)

    d.rounded_rectangle((2350,660,5330,2821),radius=74,fill="#0b1730",outline="#367493",width=8)
    label("HEAD-TO-HEAD",(2382,685,5298,1090),174,cyan)
    stats = (
        ("PRICE",lambda r:f"£{r['price_tenths']/10:.1f}m"),
        ("OWNERSHIP",lambda r:f"{r['ownership']:.1f}%"),
        ("NEXT 5 AVG FDR",lambda r:f"{r['avg_fdr']:.2f}"),
        ("NEXT OPPONENT",lambda r:r["fixture"]),
    )
    for j,(heading,value) in enumerate(stats):
        y=1105+j*414
        d.rounded_rectangle((2384,y,5296,y+379),radius=55,fill="#152a4b")
        d.rounded_rectangle((2415,y+52,3205,y+328),radius=50,fill=fills[0])
        d.rounded_rectangle((4475,y+52,5265,y+328),radius=50,fill=fills[1])
        label(heading,(3240,y+20,4440,y+358),98,muted)
        label(value(rows[0]),(2420,y+52,3200,y+328),113,accents[0])
        label(value(rows[1]),(4480,y+52,5260,y+328),113,accents[1])

    for i,r in enumerate(rows):
        x0,x1=(200,3800) if i==0 else (3880,7480)
        accent,tint=accents[i],fills[i]
        d.rounded_rectangle((x0,2864,x1,3760),radius=68,fill="#0e1e3c",outline=accent,width=7)
        d.rounded_rectangle((x0+40,2904,x1-40,3152),radius=51,fill=tint)
        label(r["verdict"],(x0+60,2904,x1-60,3152),160,accent)
        paragraph(r["why"],(x0+78,3161,x1-78,3449),101)
        d.line((x0+100,3453,x1-100,3453),fill="#385575",width=5)
        label("MAIN CONCERN",(x0+76,3470,x0+880,3725),89,accent)
        paragraph(r["concern"],(x0+895,3474,x1-85,3722),88,muted)

    label("Official Fantasy Premier League data  •  Lower FDR = easier fixtures  •  H home / A away",
          (240,3780,7440,3920),80,muted)
    approved_social_footer(canvas)
    output=Path(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    metadata=PngInfo()
    metadata.add_text("vortex_graphic_number",NUMBER)
    canvas.save(output,"PNG",compress_level=4,pnginfo=metadata)
    return output
