"""Four-club fixture rotation on the approved 8K broadcast template."""
from functools import lru_cache
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont
from PIL.PngImagePlugin import PngInfo

from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .comparison_board import contain
from .matchup import _media
from .rotation_planner import FDR

SIZE = (7680, 4320)
from .graphic_numbers import updated_label
NUMBER = updated_label("news-rotation-planner")
FONT = MASTER.parents[1] / "fonts" / "barlow-condensed" / "BarlowCondensed-Bold.ttf"


@lru_cache(maxsize=32)
def _font(size):
    return ImageFont.truetype(FONT, size)


def render_rotation_8k(plan, output, session=None):
    """Render the existing model's current, verified fixtures at native 8K."""
    if len(plan.clubs) != 4 or not 1 <= len(plan.weeks) <= 9:
        raise ValueError("Expected four clubs and up to nine upcoming gameweeks")
    if len({club["code"] for club in plan.clubs}) != 4 or tuple(sorted(set(plan.weeks))) != plan.weeks:
        raise ValueError("Rotation club codes and gameweeks must be unique and ordered")
    verify_exact_master()
    with Image.open(MASTER) as master:
        if master.width * 9 != master.height * 16:
            raise ValueError("Approved master has an unexpected aspect")
        canvas = master.convert("RGB").resize(SIZE, Image.Resampling.LANCZOS)
    d = ImageDraw.Draw(canvas)
    white, cyan, muted = "#f7faff", "#75e6f7", "#b4cbe4"

    def label(value, box, size, color=white, *, left=False, minimum=55):
        x0, y0, x1, y1 = box
        f = _font(size)
        while size > minimum and d.textlength(value,font=f) > x1-x0-24:
            size -= 2
            f = _font(size)
        if d.textlength(value,font=f) > x1-x0-24:
            raise ValueError("Official label is too wide for rotation cells")
        xa, ya, xb, yb = d.textbbox((0, 0), value, font=f)
        d.text((x0+12 if left else (x0+x1-xa-xb)/2, (y0+y1-ya-yb)/2),value,font=f,fill=color)

    d.rounded_rectangle((1580,25,6100,545),radius=52,fill="#0a1634")
    label("FPL ROTATION PLANNER",(1640,30,6040,323),238)
    label(f"GW{plan.weeks[0]}–{plan.weeks[-1]}  •  FOUR-CLUB FIXTURE MATRIX",(1640,335,6040,458),96,cyan)
    d.rounded_rectangle((5490,416,6040,530),radius=47,fill="#1d385e",outline=cyan,width=4)
    label(NUMBER,(5500,416,6030,530),78)

    left, x0, cw, gap = 205, 935, 1580, 28
    d.rounded_rectangle((left,620,7480,3505),radius=70,fill="#0c1934",outline="#3e7c9b",width=7)
    label("GAMEWEEK",(235,665,893,1040),102,muted)
    cache = {}

    def columns(client):
        for i, club in enumerate(plan.clubs):
            if len(club["fixtures"]) != len(plan.weeks) or int(club["options"]) < 1 or club["min_price"] <= 0:
                raise ValueError("Invalid rotation club details")
            x = x0+i*(cw+gap)
            crest = _media(client,club["code"],"crest",cache)
            if crest is None or not crest.getbbox():
                raise ValueError("Required official club crest unavailable")
            d.rounded_rectangle((x,665,x+cw,1040),radius=48,fill="#163657",outline="#47b9d8",width=6)
            contain(canvas,crest,(x+57,721,234,245),crop_alpha=True)
            label(club["name"],(x+332,694,x+cw-45,873),125,left=True)
            label(f'{club["options"]} options  •  from £{club["min_price"]:.1f}m',
                  (x+332,868,x+cw-45,1000),89,cyan,left=True)
    if session is None:
        with requests.Session() as client:
            columns(client)
    else:
        columns(session)

    step = 266
    for j, gw in enumerate(plan.weeks):
        y = 1068+j*step
        d.rounded_rectangle((233,y,896,y+238),radius=43,fill="#213e62")
        label(f"GW{gw}",(238,y,891,y+238),116)
        for i,club in enumerate(plan.clubs):
            x = x0+i*(cw+gap)
            matches = club["fixtures"][j]
            if not matches:
                d.rounded_rectangle((x,y,x+cw,y+238),radius=42,fill="#142641",outline="#435a78",width=3)
                label("— BLANK",(x,y,x+cw,y+238),87,muted)
                continue
            if len(matches) > 3:
                raise ValueError("Fixture count exceeds board capacity")
            cell = (cw-(len(matches)-1)*12)//len(matches)
            for k,m in enumerate(matches):
                fx = x+k*(cell+12)
                if m["venue"] not in {"H","A"} or not m["opponent"] or m["opponent"]=="TBD" or m["fdr"] not in FDR:
                    raise ValueError("Unverified fixture, venue or difficulty")
                bg,ink = FDR[m["fdr"]]
                d.rounded_rectangle((fx,y,fx+cell,y+238),radius=40,fill=bg)
                label(f'{m["opponent"]} ({m["venue"]})',(fx+8,y+10,fx+cell-8,y+158),
                      108 if len(matches)==1 else 85,ink)
                label(f'FDR {m["fdr"]}',(fx+8,y+151,fx+cell-8,y+226),63,ink)

    label("FDR  •  EASIEST",(260,3510,1450,3672),90,left=True)
    for i,(s,(fill,ink)) in enumerate(FDR.items()):
        x = 1480 + i*195
        d.rounded_rectangle((x,3546,x+167,3673),radius=27,fill=fill)
        label(str(s),(x,3546,x+167,3673),79,ink)
    label("HARDEST  •  H HOME / A AWAY  •  SIDE-BY-SIDE = MULTIPLE FIXTURES",
          (2480,3510,7440,3672),85,muted,left=True)
    label("Options = available players with 270+ season minutes; price = cheapest eligible player",
          (240,3704,7440,3917),91,muted)
    approved_social_footer(canvas)
    output = Path(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    metadata = PngInfo()
    metadata.add_text("vortex_graphic_number", NUMBER)
    canvas.save(output,"PNG",compress_level=4,pnginfo=metadata)
    return output
