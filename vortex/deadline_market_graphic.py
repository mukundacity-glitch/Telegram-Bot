"""Recreate the supplied clean-sheet table as a live, native 8K portrait board."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont, PngImagePlugin
import requests

from .brand_footer import MASTER
from .comparison_board import contain
from .matchup import _media

DIMENSIONS=(4320,7680)
NAVY="#09182C"
GOLD="#D8AF36"
WHITE="#FFFFFF"
INK="#101622"

@lru_cache(maxsize=128)
def font(size):
    return ImageFont.truetype(str(MASTER.parents[1]/"fonts/notebook/poppins/Poppins-Bold.ttf"),size)


def _crest(code):
    with requests.Session() as session:
        return code,_media(session,code,"crest",{})


def render(rows,gw,edition,path,at,*,preview=False):
    if not 2<=len(rows)<=24 or not any(row["cs"] is not None for row in rows):
        raise ValueError("Exact-score board must contain verified gameweek rows")
    board=Image.new("RGB",DIMENSIONS,WHITE)
    d=ImageDraw.Draw(board)
    crests={row[k] for row in rows for k in ("tc","oc")}
    with ThreadPoolExecutor(max_workers=8) as pool:
        logos=dict(pool.map(_crest,sorted(crests)))
    if any(value is None for value in logos.values()):
        raise ValueError("Official club crest unavailable")
    def box(x,y,w,h,bg,r=30,outline=None):
        d.rounded_rectangle((x,y,x+w,y+h),radius=r,fill=bg,outline=outline,width=5)
    def txt(v,x,y,w,n,fill=INK,anchor="mm"):
        v=str(v)
        while d.textlength(v,font=font(n))>w:
            n-=2
            if n<40:
                raise ValueError("Exact-score board text does not fit")
        d.text((x,y),v,font=font(n),fill=fill,anchor=anchor)
    def heat(v,levels):
        if v is None:
            return "#E2E6EE",INK
        if v>=levels[0]:
            return "#91DC9A",INK
        if v>=levels[1]:
            return "#72DCE6",INK
        if v>=levels[2]:
            return "#D2D7DE",INK
        return "#CE2F29",WHITE

    box(115,122,4090,320,NAVY,80,GOLD)
    txt("FANTASY PREMIER LEAGUE",2160,281,3910,258,GOLD)
    box(415,490,3490,254,NAVY,70,GOLD)
    txt(f"MODEL FORECAST – GW{gw}",2160,616,3300,210,WHITE)
    box(345,790,3630,254,GOLD,65)
    txt("PROJECTED GOALS & CLEAN SHEETS",2160,917,3400,168,NAVY)
    from .graphic_numbers import updated_label
    txt(updated_label("deadline-market-forecast")+"  •  "+("QA PREVIEW • SYNTHETIC ODDS" if preview else edition.upper())+
        "  •  "+at.astimezone(ZoneInfo("America/New_York")).strftime("%d %b %H:%M ET"),
        2160,1134,3930,103,NAVY)
    bounds=(98,720,920,1720,2350,2968,3519,4222)
    names=(("TEAM",),("VS",),("OPPONENT",),("CLEAN","SHEET %"),
           ("PROJECTED","GOALS"),("PREDICTED","SCORE"),("EXACT SCORE","PROBABILITY %"))
    for i,labels in enumerate(names):
        x,x2=bounds[i:i+2]
        box(x,1230,x2-x-8,222,NAVY,34)
        for j,label in enumerate(labels):
            txt(label,(x+x2)/2,1341+(j-(len(labels)-1)/2)*92,x2-x-21,94,WHITE)
    h=5850//len(rows)
    for n,row in enumerate(rows):
        y=1462+n*h
        badge=min(212,int(h*.88))
        for index,crest,name in ((0,row["tc"],row["team"]), (2,row["oc"],row["opp"]+f" ({row['venue']})")):
            x,x2=bounds[index:index+2]
            contain(board,logos[crest],(x+13,y+(h-badge)//2,badge,badge),crop_alpha=True)
            txt(name,x+badge+45,y+h/2,x2-x-badge-65,min(157,int(h*.62)),anchor="lm")
        txt("VS",(bounds[1]+bounds[2])/2,y+h/2,bounds[2]-bounds[1]-18,min(101,int(h*.53)),NAVY)
        values=(row["cs"],row["goals"],row["score"],row["prob"])
        strings=(f"{row['cs']:.0f}% · {row['source']}" if row["cs"] is not None else "—",
                 f"{row['goals']:.2f}" if row["goals"] is not None else "—",row["score"],
                 f"{row['prob']:.1f}%" if row["prob"] is not None else "—")
        for k,(val,s) in enumerate(zip(values,strings),3):
            x,x2=bounds[k:k+2]
            bg,ink=(heat(val,(40,30,25)) if k==3 else heat(val,(2,1.35,1)) if k==4 else
                    (WHITE,INK) if k==5 else ("#C5F0AF",INK) if val is not None else ("#E2E6EE",INK))
            box(x,y+5,x2-x-8,h-10,bg,45)
            txt(s,(x+x2)/2,y+h/2,x2-x-25,min(172,int(h*.64)),ink)
        d.line((98,y+h,4222,y+h),fill="#D7DCE0",width=3)
    box(95,7370,4130,243,NAVY,62)
    txt("FPL VORTEX  •  M: THE ODDS API  •  S: SOLIO MODEL",2160,7450,3950,100,GOLD)
    txt("Exact score is a model estimate • — means no inputs  •  @FPLVORTEXM",2160,7545,3940,78,WHITE)
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    metadata=PngImagePlugin.PngInfo()
    from .graphic_numbers import updated_label
    metadata.add_text("vortex_graphic_number",updated_label("deadline-market-forecast"))
    board.save(path,compress_level=6,format="PNG",pnginfo=metadata)
    if path.stat().st_size>8_000_000:
        board.quantize(colors=256,dither=Image.Dither.NONE).save(path,format="PNG",
                optimize=True,pnginfo=metadata)
    if path.stat().st_size>8_000_000:
        raise ValueError("Market board exceeds delivery attachment bounds")
    return path
