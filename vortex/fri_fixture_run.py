"""Friday fixture watch: current official FDR, not a points projection."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from math import isfinite
from pathlib import Path

from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .comparison_board import contain
from .fpl import upcoming_deadline
from .graphic_numbers import updated_label
from .wed_most_sold import FDR, _asset, _font

KEY = "fri-fixture-run"
TITLE = "Five-Gameweek Fixture Watch"


def rank_clubs(snapshot, weeks):
    teams = snapshot.teams
    if len(teams) != 20 or len({v["code"] for v in teams.values()}) != 20:
        raise ValueError("Fixture Watch needs 20 verified clubs")
    by_club = defaultdict(list)
    events, seen = set(), set()
    for match in snapshot.fixtures:
        week = match.get("event")
        if week not in weeks:
            continue
        fid = match["id"]
        home, away = match["team_h"], match["team_a"]
        if (fid in seen or home == away or home not in teams or away not in teams
                or match.get("started") is True or match.get("finished") is True):
            raise ValueError("Invalid or closed official fixture")
        seen.add(fid)
        events.add(week)
        for club, other, side in ((home, away, "H"), (away, home, "A")):
            difficulty = match.get(f"team_{side.lower()}_difficulty")
            if type(difficulty) is not int or not 1 <= difficulty <= 5:
                raise ValueError("Missing official fixture difficulty")
            by_club[club].append((week, fid, teams[other]["short_name"], side, difficulty))
    if events != set(weeks) or set(by_club) != set(teams):
        raise ValueError("Fixture Watch is missing official schedule coverage")
    clubs = []
    for club_id, matches in by_club.items():
        team = teams[club_id]
        grade = Fraction(sum(m[-1] for m in matches), len(matches))
        clubs.append((grade, dict(id=club_id, club=team["name"], crest=team["code"],
                                 short=team["short_name"], fixtures=sorted(matches),
                                 average=f"{float(grade):.2f}")))
    clubs.sort(key=lambda entry: (entry[0], entry[1]["club"]))
    last = None
    for i, (grade, club) in enumerate(clubs, 1):
        if grade != last:
            rank = i
            last = grade
        club["rank"] = rank
    return [r for _, r in clubs]


def shortlist(snapshot, club):
    picks = []
    for pos, name in enumerate(("GK", "DEF", "MID", "FWD"), 1):
        pool = [p for p in snapshot.players
                if p.get("team") == club["id"] and p.get("element_type") == pos
                and p.get("status") == "a" and p.get("chance_of_playing_next_round") in (None, 100)
                and type(p.get("minutes")) is int and p["minutes"] >= 90
                and type(p.get("total_points")) is int and type(p.get("now_cost")) is int
                and p["now_cost"] > 0 and p.get("web_name") and snapshot.photo_code(p)]
        scored = []
        for p in pool:
            form = float(p["form"])
            if not isfinite(form) or form < 0:
                raise ValueError("Invalid official player form")
            scored.append((form, p))
        if not scored:
            continue
        _, p = min(scored, key=lambda entry: (-entry[0], -entry[1]["total_points"],
                                             -entry[1]["minutes"], entry[1]["id"]))
        picks.append(dict(name=p["web_name"], cost=snapshot.price(p), role=name,
                          photo=snapshot.photo_code(p), points=p["total_points"]))
    if len(picks) < 2:
        raise ValueError("Insufficient verified player data for the leading club")
    return picks


def build(snapshot, now):
    gw = snapshot.gameweek()
    deadline = upcoming_deadline(snapshot)
    if deadline is None or deadline <= now:
        raise ValueError("No eligible upcoming FPL deadline")
    weeks = list(range(gw, gw + 5))
    if not set(weeks) <= {e["id"] for e in snapshot.events}:
        raise ValueError("Five official gameweeks are not available")
    clubs = rank_clubs(snapshot, weeks)
    picks = shortlist(snapshot, clubs[0])
    lead = clubs[0]
    tied = clubs[1]["rank"] == 1
    qualifier = "share the easiest run" if tied else "have the easiest run"
    # Use the official scale and visible cards, never guarantee returns.
    compare = " or ".join(p["name"] for p in picks[-2:])
    caption = (
        f"{updated_label(KEY)} • {lead['club']} {qualifier} in GW{gw}–{weeks[-1]} "
        f"by official FPL difficulty ({lead['average']}/5). 👀 "
        f"Would you start with {compare}, or go for a triple-up? 👊🏻 "
        "Follow @FPLVORTEXM for more. #FPL #FPLCommunity #FPLVortex"
    )
    return {"title": TITLE, "caption": caption,
            "facts": {"weeks": weeks, "clubs": clubs, "picks": picks, "tied": tied}}


def render(board, snapshot, path):
    verify_exact_master()
    facts = board["facts"]
    weeks, clubs, picks = facts["weeks"], facts["clubs"][:4], facts["picks"]
    media_keys = {("crest", c["crest"]) for c in clubs} | {("photo", p["photo"]) for p in picks}
    with ThreadPoolExecutor(max_workers=8) as pool:
        media = dict(pool.map(_asset, sorted(media_keys)))
    with Image.open(MASTER) as master:
        canvas = master.convert("RGB").resize((7680, 4320), Image.Resampling.LANCZOS)
    d = ImageDraw.Draw(canvas)
    navy, panel, white, cyan, mint = "#0B1932", "#162B45", "#F5FAFF", "#96E2FC", "#79F4B3"

    def box(x, y, w, h, fill=navy, r=24):
        d.rounded_rectangle((x, y, x+w, y+h), radius=r, fill=fill)

    def txt(s, x, y, w, font, color=white, anchor="mm"):
        while d.textlength(s, font=_font(font)) > w:
            font -= 2
            if font < 40:
                raise ValueError(f"Fixture Watch text cannot fit: {s!r}")
        d.text((x, y), s, font=_font(font), fill=color, anchor=anchor)

    label = updated_label(KEY)
    box(1510, 26, 4660, 494)
    txt("FIVE-GAMEWEEK FIXTURE WATCH", 3840, 179, 4480, 224)
    txt(f"{label}  •  GW{weeks[0]}–{weeks[-1]}  •  OFFICIAL FIXTURE DIFFICULTY",
        3840, 404, 4460, 113, cyan)
    box(96, 534, 7488, 3224, "#0B1932", 44)
    box(110, 550, 7460, 338, panel)
    lead = clubs[0]
    contain(canvas, media["crest", lead["crest"]], (185, 592, 244, 240), crop_alpha=True)
    txt(lead["club"].upper() + ("  •  JOINT EASIEST" if facts["tied"] else "  •  EASIEST RUN"),
        490, 709, 5330, 170, mint, "lm")
    txt(lead["average"] + " AVG FDR", 7298, 711, 1660, 165, white, "rm")

    for i, p in enumerate(picks):
        width = 7460 // len(picks)
        x = 110 + width*i
        box(x+14, 929, width-28, 1290, panel, 38)
        contain(canvas, media["photo", p["photo"]], (x+70, 970, width-140, 850),
                bottom=True, crop_alpha=True)
        box(x+35, 1787, width-70, 291, "#234168")
        txt(p["name"].upper(), x+width/2, 1919, width-130, 158)
        txt(p["role"] + "  •  " + p["cost"], x+width/2, 2137, width-130, 101, mint)

    columns = [1740+1025*i for i in range(5)]
    box(110, 2315, 7460, 199, "#183E59")
    txt("RUN COMPARISON", 155, 2409, 1450, 105, cyan, "lm")
    for x, gw in zip(columns, weeks):
        txt(f"GW{gw}", x+485, 2409, 915, 115, cyan)
    txt("AVG", 7240, 2409, 560, 113, cyan)

    for index, club in enumerate(clubs):
        y = 2550 + index*308
        box(110, y, 7460, 286, panel if index % 2 == 0 else navy)
        txt(f"{club['rank']:02d}", 193, y+140, 150, 106, mint)
        contain(canvas, media["crest", club["crest"]], (299, y+58, 171, 171), crop_alpha=True)
        txt(club["club"], 507, y+112, 1170, 142, white, "lm")
        txt(f"{len(club['fixtures'])} matches", 511, y+214, 990, 74, cyan, "lm")
        txt(club["average"], 7240, y+140, 600, 159, mint)
        for x, gw in zip(columns, weeks):
            games = [m for m in club["fixtures"] if m[0] == gw]
            if not games:
                box(x, y+32, 970, 222, "#26384E")
                txt("BLANK", x+485, y+143, 920, 81, "#ADBACC")
                continue
            h = 226//len(games)
            for j, (_, _, opp, side, rating) in enumerate(games):
                bg, fg = FDR[rating]
                yy = y+30+j*h
                box(x, yy, 970, h-5, bg, min(27, h//4))
                txt(f"{opp} ({side})  ·  {rating}", x+485, yy+(h-5)/2,
                    930, min(133, int(h*.62)), fg)
    txt("Official FPL  •  1 easiest, 5 hardest  •  Average per match  •  H home / A away  •  Player cards: FPL form leaders by position",
        3840, 3888, 7320, 83, cyan)
    approved_social_footer(canvas)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = PngInfo()
    meta.add_text("vortex_graphic_number", label)
    canvas.save(path, format="PNG", compress_level=6, pnginfo=meta)
    return path
