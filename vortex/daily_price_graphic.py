"""Native 8K price board over the exact approved Telegram/Discord master."""
from datetime import datetime
from functools import lru_cache
from math import isfinite
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from PIL import Image, ImageDraw, ImageFont
from PIL.PngImagePlugin import PngInfo
from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .comparison_board import contain
from .editorial_inputs import RequiredInput
from .graphic_numbers import updated_label
from .matchup import _image_from_url, _media
from .price_prediction_board import SOURCE

SIZE = (7680, 4320)
UK = ZoneInfo("Europe/London")
FONT = MASTER.parents[1] / "fonts" / "barlow-condensed" / "BarlowCondensed-Bold.ttf"


@lru_cache(maxsize=32)
def _font(size):
    return ImageFont.truetype(FONT, size)


def _portrait(session, code):
    if type(code) is not int or code <= 0:
        return None
    hosts = (
        f"https://resources.premierleague.com/premierleague25/photos/players/250x250/{code}.png",
        f"https://resources.premierleague.com/premierleague25/photos/players/110x140/{code}.png",
        f"https://resources.premierleague.com/premierleague/photos/players/250x250/p{code}.png",
        f"https://images.fantasy.premierleague.com/premierleague/photos/players/250x250/p{code}.png",
    )
    return next((im for url in hosts if (im := _image_from_url(session, url)) is not None), None)


def _prices(item, confirmed, direction, player):
    if confirmed:
        old, new = item["from_tenths"], item["to_tenths"]
        if any(type(x) is not int or x <= 0 for x in (old,new)) or direction*(new-old) <= 0:
            raise RequiredInput("Official confirmed prices inconsistent")
        return f"£{old/10:.1f}m to £{new/10:.1f}m", "MOVE", f"{'+' if direction > 0 else '−'}£{abs(new-old)/10:.1f}m"
    cost, band, progress = item["price_tenths"], item["likelihood_band"], item["projected_threshold_progress_percent"]
    if (type(cost) is not int or cost <= 0 or player.get("now_cost") != cost or
            type(band) is not int or not -5 <= band <= 5 or type(progress) not in (int,float) or
            not isfinite(progress) or direction*progress <= 0):
        raise RequiredInput("Official warning price evidence inconsistent")
    return f"£{cost/10:.1f}m", f"BAND {band:+d}", f"{abs(progress):.1f}%"


def render(payload, snapshot, output, *, session=None):
    """Raise RequiredInput on unverified identity/crest; never substitute generated art."""
    edition = payload.get("edition")
    if edition not in ("daily-price-confirmed", "daily-price-warning") or payload.get("source") != SOURCE:
        raise RequiredInput("Unrecognized official price edition")
    confirmed = edition == "daily-price-confirmed"
    number = updated_label("migrated-confirmed-price" if confirmed else "price-prediction")
    update = datetime.fromisoformat(payload["update_at"])
    if update.tzinfo is None:
        raise RequiredInput("Official price update must carry a timezone")
    verify_exact_master()
    with Image.open(MASTER) as master:
        canvas = master.convert("RGB").resize(SIZE, Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(canvas)
    white, muted, cyan = "#f3f8ff", "#b4cce5", "#72e9ff"
    def label(value,x,y,w,size,color=white,center=False):
        face = _font(size)
        while draw.textlength(value,font=face) > w and size > 55:
            size -= 2
            face = _font(size)
        if draw.textlength(value,font=face) > w:
            raise RequiredInput("Verified display label exceeds the approved board")
        draw.text((x+(w-draw.textlength(value,font=face))/2 if center else x,y),value,font=face,fill=color)

    # Header uses just the middle of the master, retaining authentic corner marks.
    draw.rectangle((1610,25,6070,545),fill="#091636")
    label("CONFIRMED PRICE CHANGES" if confirmed else "PRICE CHANGE WATCH",1610,32,4460,245,white,True)
    when = update.astimezone(UK).strftime("%d %b %Y  •  %H:%M UK")
    label(("LAST 24H  •  " if confirmed else "EXPECTED UPDATE  •  ")+when,1650,337,4380,102,cyan,True)
    draw.rounded_rectangle((5500,405,6020,527),radius=48,fill="#193458",outline=cyan,width=4)
    label(number,5510,408,500,75,white,True)
    if not payload["rises"] and not payload["falls"] and not (confirmed and payload.get("compared_players")):
        raise RequiredInput("No verified price changes or candidates")
    key = "code" if confirmed else "id"
    identified = {}
    for p in snapshot.players:
        if type(p.get(key)) is not int or p[key] in identified:
            raise RequiredInput("Invalid official player identities")
        identified[p[key]] = p
    cache, seen = {}, set()

    def side(rows, x, accent, dark, heading, direction, client, older=()):
        if confirmed:
            rows = sorted(rows,key=lambda r: (-abs(r["to_tenths"]-r["from_tenths"]),r["code"]))
        panel = 3570
        draw.rounded_rectangle((x,665,x+panel,3695),radius=75,fill="#0b1732",outline=accent,width=9)
        draw.rounded_rectangle((x+16,684,x+panel-16,910),radius=55,fill=dark)
        label(f"{heading}  |  {len(rows)} NEW" if confirmed else heading,x+100,691,2050,156,accent)
        label(("PRICE CHANGE" if confirmed else "LIKELIHOOD / TARGET %"),x+2200,748,1210,76,white,True)
        display = [(r, False) for r in rows[:10]] + [(r, True) for r in older[:max(0, 10-len(rows))]]
        if not display:
            label("No verified movements" if confirmed else "No verified candidates",x+90,1045,panel-180,110,muted,True)
        if len(rows) > 10:
            label(f"Showing 10 of {len(rows)} new moves",x+80,3565,panel-160,65,muted,True)
        elif confirmed and len(display) < 8:
            label("No more verified recent moves",x+80,3565,panel-160,65,muted,True)
        for i, (item, historical) in enumerate(display):
            player = identified.get(item[key])
            if not player or item[key] in seen or player.get("web_name") != item.get("name"):
                raise RequiredInput("Official price row could not be matched uniquely")
            seen.add(item[key])
            current, tag, metric = _prices(item,confirmed,direction,player)
            if confirmed:
                tag = datetime.fromisoformat(item["observed_at"]).astimezone(UK).strftime("%d %b").upper()+" OLD" if historical else "24H MOVE"
            code = snapshot.photo_code(player)
            if ("photo",code) not in cache:
                cache["photo",code] = _portrait(client,code)
            picture = cache["photo",code]
            crest = _media(client,snapshot.team_code(player),"crest",cache)
            if crest is None or not crest.getbbox():
                raise RequiredInput(f"Official club crest missing for player {player['id']}")
            y = 939 + i*262
            draw.rounded_rectangle((x+30,y,x+panel-30,y+240),radius=43,fill="#102036" if historical else "#132646")
            draw.rounded_rectangle((x+30,y+31,x+44,y+209),radius=7,fill=muted if historical else accent)
            if picture is not None and picture.getbbox():
                contain(canvas,picture,(x+71,y+8,232,229),bottom=True,crop_alpha=True)
            else:
                contain(canvas,crest,(x+95,y+52,154,150),crop_alpha=True)
            contain(canvas,crest,(x+325,y+137,73,77),crop_alpha=True)
            label(item["name"],x+325,y+3,1690,118)
            label(snapshot.team(player),x+428,y+133,1510,75,muted)
            label(current,x+1880,y+50,825,88,white,True)
            label(tag,x+2680,y+25,800,69,muted,True)
            label(metric,x+2680,y+101,800,92,accent,True)

    def layout(client):
        side(payload["rises"],200,"#63f0ad","#123d39","PRICE RISES",1,client,payload.get("older_rises",()))
        side(payload["falls"],3910,"#ff879d","#4b203e","PRICE DROPS",-1,client,payload.get("older_falls",()))
    if session is None:
        with requests.Session() as client:
            layout(client)
    else:
        layout(session)
    note = ("Official FPL  •  24H MOVE = latest update  •  OLD = earlier verified change (dated)"
            if confirmed else "Official FPL forecast  •  Target progress is not probability  •  Moves are not guaranteed")
    label(note,270,3740,7140,76,muted,True)
    approved_social_footer(canvas)
    output = Path(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    metadata = PngInfo()
    metadata.add_text("vortex_graphic_number", number)
    canvas.save(output,"PNG",compress_level=4,pnginfo=metadata)
    return output
