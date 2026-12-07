"""Independent Friday spotlight from official FPL season-to-date keeper totals."""
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from math import ceil
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .comparison_board import contain
from .graphic_numbers import updated_label
from .wed_most_sold import _asset, _font

KEY = "fri-keeper-spotlight"
TITLE = "Goalkeeper Spotlight"
MIN_MINUTES = 450
ET = ZoneInfo("America/New_York")


def compare(snapshot):
    keepers = []
    seen = set()
    for p in snapshot.players:
        if p.get("element_type") != 1:
            continue
        minutes = p.get("minutes")
        if type(minutes) is not int or minutes < 0:
            raise ValueError("Official goalkeeper minutes are incomplete")
        if minutes < MIN_MINUTES:
            continue
        saves, conceded, pid = p.get("saves"), p.get("goals_conceded"), p.get("id")
        if (any(type(n) is not int or n < 0 for n in (saves, conceded))
                or type(pid) is not int or pid in seen or p.get("team") not in snapshot.teams
                or not p.get("web_name") or not snapshot.team_code(p) or not snapshot.photo_code(p)
                or type(p.get("now_cost")) is not int or p["now_cost"] <= 0):
            raise ValueError("Official goalkeeper identity or statistics cannot be verified")
        seen.add(pid)
        keepers.append({
            "id": pid, "name": snapshot.name(p), "club": snapshot.team(p),
            "crest": snapshot.team_code(p), "photo": snapshot.photo_code(p),
            "price": snapshot.price(p), "minutes": minutes, "saves": saves, "conceded": conceded,
        })
    if len(keepers) < 5:
        raise ValueError("Goalkeeper Spotlight requires at least five keepers with 450+ minutes")

    def rate(row, field):
        return Fraction(90 * row[field], row["minutes"])

    saved = sorted(keepers, key=lambda r: (-rate(r, "saves"), rate(r, "conceded"), r["id"]))
    conceded = sorted(keepers, key=lambda r: (rate(r, "conceded"), -rate(r, "saves"), r["id"]))
    leaders = [saved[0].copy(), conceded[0].copy()]
    leaders[0]["tied"] = rate(saved[0], "saves") == rate(saved[1], "saves")
    leaders[1]["tied"] = rate(conceded[0], "conceded") == rate(conceded[1], "conceded")
    rows = {r["id"]: r for r in (*saved[:5], *conceded[:5])}
    if len(rows) < min(8, len(saved)):
        for row in saved:
            rows.setdefault(row["id"], row)
            if len(rows) >= min(8, len(saved)):
                break
    metrics = {"sv90": "saves", "gc90": "conceded"}

    def values(row):
        return {**row, **{key: float(rate(row, col)) for key, col in metrics.items()}}

    return {
        "n": len(keepers),
        "medians": {key: float(median(rate(r, col) for r in keepers)) for key, col in metrics.items()},
        "leaders": [values(r) for r in leaders],
        "rows": [values(r) for r in saved if r["id"] in rows],
    }


def build(snapshot, now):
    stats = compare(snapshot)
    saved, conceded = stats["leaders"]
    same = saved["id"] == conceded["id"]
    if same:
        opener = (f"{saved['name']} is {'joint top' if saved['tied'] else 'top'} for saves "
                  f"({saved['sv90']:.2f}/90) and {'joint lowest' if conceded['tied'] else 'lowest'} "
                  f"for goals conceded ({conceded['gc90']:.2f}/90).")
    else:
        opener = (f"{saved['name']}: {'joint-most' if saved['tied'] else 'most'} saves "
                  f"({saved['sv90']:.2f}/90). {conceded['name']}: "
                  f"{'joint-fewest' if conceded['tied'] else 'fewest'} conceded ({conceded['gc90']:.2f}/90).")
    title = f"{updated_label(KEY)} • {TITLE}"
    caption = (f"{title}\n{opener} Would you take the saves or back the defence? 🧤 "
               "Follow @FPLVORTEXM for more. #FPL #FPLCommunity #FPLVortex")
    return {"title": TITLE, "caption": caption,
            "facts": {**stats, "date": snapshot.fetched_at.astimezone(ET).date().isoformat()}}


def render(board, snapshot, path):
    verify_exact_master()
    info, label = board["facts"], updated_label(KEY)
    leaders, rows = info["leaders"], info["rows"]
    keys = {("crest", r["crest"]) for r in (*leaders, *rows)}
    keys |= {("photo", r["photo"]) for r in leaders}
    with ThreadPoolExecutor(max_workers=8) as pool:
        media = dict(pool.map(_asset, sorted(keys)))
    with Image.open(MASTER) as master:
        im = master.convert("RGB").resize((7680, 4320), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(im)
    navy, card, line = "#0A162C", "#142943", "#2D4B63"
    white, muted, cyan, amber = "#F7FAFF", "#B7CCD9", "#66E7FB", "#FFD489"

    def box(x, y, w, h, fill=card, r=30, outline=None):
        draw.rounded_rectangle((x, y, x+w, y+h), radius=r, fill=fill, outline=outline, width=4)

    def txt(s, x, y, width, size, color=white, anchor="lm"):
        while draw.textlength(s, font=_font(size)) > width:
            size -= 2
            if size < 43:
                raise ValueError("Unexpectedly long Goalkeeper Spotlight label")
        draw.text((x, y), s, anchor=anchor, font=_font(size), fill=color)

    box(1515, 25, 4650, 469, navy)
    txt("GOALKEEPER SPOTLIGHT", 3840, 169, 4420, 263, white, "mm")
    txt(f"{label}  •  SAVES VS GOALS CONCEDED  •  PER 90", 3840, 385, 4380, 128, cyan, "mm")
    box(110, 548, 7458, 3200, navy, 44)

    for i, (r, accent, metric, heading) in enumerate(zip(
        leaders, (cyan, amber), ("sv90","gc90"),
        ("MOST SAVES", "FEWEST GOALS CONCEDED"),
    )):
        x = 150+3710*i
        box(x, 585, 3650, 1040, card, 45, line)
        box(x+34, 637, 20, 923, accent, 10)
        contain(im, media["photo", r["photo"]], (x+90, 665, 1140, 920),
                crop_alpha=True, bottom=True)
        contain(im, media["crest", r["crest"]], (x+1280, 807, 218, 218), crop_alpha=True)
        txt(("JOINT " if r["tied"] else "") + heading, x+1280, 742, 2170, 109, accent)
        txt(r["name"], x+1540, 904, 1980, 207)
        txt(f"{r['club']}   •   {r['price']}   •   {r['minutes']:,} MIN",
            x+1280, 1090, 2200, 110, muted)
        txt(f"{r[metric]:.2f}", x+1280, 1364, 1100, 350, accent)
        txt("/ 90 MIN", x+2330, 1428, 1110, 130, accent)

    box(150, 1667, 7360, 248, "#1B3550")
    txt("KEEPER COMPARISON", 216, 1738, 1930, 116)
    txt(f"{info['n']} qualified  •  shortlist shown", 216, 1850, 1930, 79, muted)
    max_rate = max(1, ceil(max(max(r["sv90"], r["gc90"]) for r in rows)))
    columns = ((2200,"sv90","SAVES / 90",cyan),(4830,"gc90","CONCEDED / 90",amber))
    for x, metric, heading, accent in columns:
        txt(heading, x, 1737, 2250, 118, accent)
        txt(f"Median {info['medians'][metric]:.2f}  •  scale 0–{max_rate}",
            x, 1850, 2400, 84, muted)
    row_height = min(237, 1780//len(rows))
    for i, r in enumerate(rows):
        y = 1958+i*row_height
        box(150,y,7360,row_height-11,card if i % 2 == 0 else "#102037",18)
        contain(im, media["crest",r["crest"]], (214,y+23,128,row_height-56), crop_alpha=True)
        txt(r["name"], 387, y+(row_height-11)/2, 1730, min(130,int(row_height*.67)))
        for x, metric, _, accent in columns:
            bar_width = 1670
            bar_x, bar_y = x, y+int(row_height*.35)
            h = int(row_height*.24)
            box(bar_x,bar_y,bar_width,h,"#29435A",h//2)
            w = round(bar_width * r[metric] / max_rate)
            if w:
                box(bar_x,bar_y,w,h,accent,min(h//2,w//2))
            mid = bar_x + round(bar_width * info["medians"][metric] / max_rate)
            if mid <= bar_x+bar_width:
                draw.line((mid,bar_y-11,mid,bar_y+h+11), fill=white, width=6)
            txt(f"{r[metric]:.2f}", x+2250, y+(row_height-11)/2, 495, 116, accent, "rm")

    txt(f"Official FPL season totals  •  {MIN_MINUTES}+ minutes  •  White ticks = eligible-keeper medians  •  Updated {info['date']} ET",
        3840, 3808, 7250, 91, muted, "mm")
    txt("Conceded rate reflects team defence as well as the keeper. No projected points or recommendations.",
        3840, 3890, 7250, 82, muted, "mm")
    approved_social_footer(im)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = PngInfo()
    meta.add_text("vortex_graphic_number", label)
    im.save(path, format="PNG", compress_level=6, pnginfo=meta)
    return path
