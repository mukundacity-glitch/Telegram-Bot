"""Native 8K two-panel press roundup on the approved Vortex master."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
import re
from urllib.parse import urlsplit

from PIL import Image, ImageDraw, ImageFont, ImageOps
from PIL.PngImagePlugin import PngInfo

from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .press_graphic import _crest, _portrait, featured_player
from .publishing_window import ZONE

SIZE = (7680, 4320)
FONT = MASTER.parents[1] / "fonts/barlow-condensed/BarlowCondensed-Bold.ttf"
WATCH = re.compile(r"\b(?:injur\w*|doubt\w*|fitness test|suspend\w*|rotation|workload|minutes|ruled out|still out|remains? out|unavailable|"
                   r"miss(?:es|ing|ed)?\b|knock|assess\w*|sore)\b", re.I)
CLEAR = re.compile(r"\b(?:no (?:new )?(?:injur\w*|fitness issues?)|no concerns|fully fit|cleared to return)\b", re.I)


def sections(day, names, facts):
    """Preserve source wording, not inferred diagnoses or transfer projections."""
    rows = ([], [])
    cutoff = min(day["data_at"], day["deadline"])
    for key, item in sorted(facts.items(), key=lambda p: str(p[1].get("published", "")), reverse=True):
        if key not in names:
            continue
        try:
            published = datetime.fromisoformat(item["published"].replace("Z", "+00:00"))
            url = urlsplit(item["url"])
            note = " ".join(item["news"].split())
            if not note or not url.hostname or url.scheme != "https" or not published.tzinfo or not cutoff - timedelta(days=6) <= published <= cutoff:
                continue
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
        # Only a display grouping. Do not turn tentative source news into a ruled-out claim.
        lane = int(bool(WATCH.search(CLEAR.sub("", note))))
        rows[lane].append((key, note, item))
    return rows


def fixture_chips(day, club, teams):
    fixtures = []
    for value in day.get("fixtures", ()):
        if (type(value.get("event")) is not int or value["event"] < day["gw"]
                or club not in (value.get("team_h"), value.get("team_a"))):
            continue
        try:
            kickoff = datetime.fromisoformat(value["kickoff_time"].replace("Z", "+00:00"))
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
        if kickoff.tzinfo and kickoff > day["data_at"]:
            fixtures.append((value["event"], kickoff, value))
    fixtures.sort(key=lambda row: row[:2])
    result = []
    for _, _, match in fixtures[:3]:
        home = club == match["team_h"]
        opponent = teams.get(match["team_a"] if home else match["team_h"], {})
        short = opponent.get("short_name")
        if isinstance(short, str) and re.fullmatch(r"[A-Z0-9]{2,4}", short):
            result.append(f"{short} ({'H' if home else 'A'})")
    return result


@lru_cache(maxsize=128)
def face(size, body=False):
    return ImageFont.truetype("DejaVuSans.ttf" if body else FONT, size * 4)


def render(path, day, names, facts, *, teams, crest_fetch=_crest, portrait_fetch=_portrait):
    lanes = sections(day, names, facts)
    if not sum(map(len, lanes)):
        raise ValueError("No current verifiable press reports to render")
    verify_exact_master()
    with Image.open(MASTER) as source:
        canvas = source.convert("RGB").resize(SIZE, Image.Resampling.LANCZOS)
    d = ImageDraw.Draw(canvas)
    white, soft, cyan, gold = "#f5f8ff", "#c7d8ed", "#69dfff", "#ffd267"

    def px(box):
        return tuple(round(v * 4) for v in box)

    def rect(box, fill, edge=None, radius=14, width=2):
        d.rounded_rectangle(px(box), radius=radius * 4, fill=fill, outline=edge, width=width * 4)

    def fit(x, y, value, width, size, color=white, anchor="lt", body=False, floor=14):
        value = " ".join(str(value).split())
        while size > floor and d.textlength(value, font=face(size, body)) > width * 4:
            size -= 1
        if d.textlength(value, font=face(size, body)) > width * 4:
            while value and d.textlength(value + "…", font=face(size, body)) > width * 4:
                value = value[:-1]
            value = value.rstrip() + "…"
        d.text(px((x, y)), value, font=face(size, body), anchor=anchor, fill=color)

    def paragraph(x, y, value, width, max_lines=4):
        lines, line = [], ""
        for word in value.split():
            candidate = (line + " " + word).strip()
            if line and d.textlength(candidate,font=face(28, True)) > width*4:
                lines.append(line)
                line = word
            else:
                line = candidate
        if line:
            lines.append(line)
        if len(lines) > max_lines:
            lines[max_lines-1] = lines[max_lines-1].rstrip(".") + "…"
        for index, line in enumerate(lines[:max_lines]):
            fit(x, y + 32*index, line, width, 28, body=True, floor=22)

    def badge(pic, box):
        if pic is None:
            return
        a,b,c,e = px(box)
        trim = pic.convert("RGBA")
        bbox = trim.getbbox()
        if not bbox:
            return
        trim = ImageOps.contain(trim.crop(bbox), (c-a,e-b), Image.Resampling.LANCZOS)
        canvas.paste(trim, (a+(c-a-trim.width)//2,b+(e-b-trim.height)//2), trim)

    rect((414,11,1506,158), "#0c1837", "#2378ab", 14)
    fit(960,23,"FPL PRESS CONFERENCE ROUNDUP",1030,68,anchor="mt")
    fit(960,96,f"GAMEWEEK {day['gw']}  •  VERIFIED TEAM NEWS",1020,36,gold,anchor="mt")
    if day.get("preview"):
        fit(960,138,"HISTORICAL PREVIEW  •  NOT FOR PUBLISHING",1020,19,cyan,anchor="mt")
    shown = [row for lane in lanes for row in lane[:3]]
    with ThreadPoolExecutor(max_workers=6) as pool:
        def media(row):
            key, _, item = row
            player = featured_player(day.get("players", ()), {key: item})
            return key, crest_fetch((teams or {}).get(int(key), {})), portrait_fetch(player) if player else None, player
        art = {k: (crest, portrait, player) for k, crest, portrait, player in pool.map(media, shown)}
    for x, lane, label, accent in ((60,lanes[0],"TEAM NEWS & AVAILABILITY","#70edbc"),
                                   (976,lanes[1],"INJURY & MINUTES WATCH",gold)):
        rect((x,180,x+884,902),"#091737","#42ccff",20)
        rect((x+19,193,x+865,252),"#143755" if x==60 else "#352d39",accent,11)
        fit(x+442,203,label,815,42,accent,anchor="mt")
        for index,(key,note,_item) in enumerate(lane[:3]):
            y=268+207*index
            rect((x+17,y,x+867,y+192),"#13264a","#345a83")
            crest, portrait, player = art[key]
            badge(crest,(x+33,y+12,x+105,y+83))
            if portrait:
                photo = portrait.convert("RGBA")
                box = photo.getbbox()
                if box:
                    photo = photo.crop(box)
                    photo = photo.crop((0,0,photo.width,round(photo.height*.52)))
                    badge(photo,(x+108,y+34,x+200,y+144))
                fit(x+150,y+151,player["web_name"],116,21,accent,anchor="mt")
            else:
                d.line(px((x+122,y+20,x+122,y+169)),fill="#386087",width=7)
            start=x+214 if portrait else x+145
            fit(start,y+15,names[key].upper(),x+843-start,38,accent)
            chips = fixture_chips(day, int(key), teams or {})
            paragraph(start,y+61,note,x+843-start,max_lines=3 if chips else 4)
            if chips:
                fit(start,y+163,"NEXT FIXTURES",142,22,cyan)
                for i, chip in enumerate(chips):
                    left = start + 146 + i*128
                    rect((left,y+158,left+116,y+186),"#1d3a59","#5496bf",7,1)
                    fit(left+58,y+162,chip,107,22,anchor="mt")
        if not lane:
            fit(x+442,365,"No verified update in this section yet.",825,33,soft,anchor="mt",body=True)
    count = sum(map(len, lanes))
    deadline=day["deadline"].astimezone(ZONE).strftime("%a %d %b, %I:%M %p ET")
    stamp=day["data_at"].astimezone(ZONE).strftime("%I:%M %p ET")
    rect((79,912,1841,978),"#122245",gold,13)
    fit(104,927,"VORTEX VERDICT",303,40,gold)
    fit(420,920,f"{count}/{len(names)} clubs verified  •  Check flagged players before locking transfers",1390,32)
    fit(420,951,f"FPL deadline: {deadline}   |   Data as of {stamp}   |   Full club sources in caption",1390,23,soft)
    approved_social_footer(canvas)
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(".preview.tmp.png")
    info=PngInfo()
    info.add_text("vortex_edition","press-roundup")
    info.add_text("vortex_gameweek",str(day["gw"]))
    info.add_text("vortex_preview","historical" if day.get("preview") else "false")
    try:
        canvas.save(tmp,format="PNG",pnginfo=info,compress_level=5)
        if tmp.stat().st_size > 8_000_000:
            raise ValueError("8K press image exceeds both-platform house limit")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path
