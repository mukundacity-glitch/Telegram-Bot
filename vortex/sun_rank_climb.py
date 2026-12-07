"""Six-gameweek decision checkpoints from the official FPL fixture list."""
from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .comparison_board import contain
from .graphic_numbers import updated_label
from .wed_most_sold import _asset, _font

KEY = "sun-rank-climb"
TITLE = "Six-Gameweek Rank-Climb Plan"


def build(snapshot, now):
    start = snapshot.gameweek()
    weeks = list(range(start, start + 6))
    if not set(weeks) <= {e["id"] for e in snapshot.events}:
        raise ValueError("Six upcoming gameweeks are not available")
    clubs = snapshot.teams
    runs = {k: [[] for _ in weeks] for k in clubs}
    seen = set()
    for f in snapshot.fixtures:
        if f.get("event") not in weeks:
            continue
        h, a, fid = f["team_h"], f["team_a"], f["id"]
        if h == a or h not in clubs or a not in clubs or fid in seen or f.get("started") or f.get("finished"):
            raise ValueError("Invalid or stale FPL fixture")
        seen.add(fid)
        for club, opp, side in ((h, a, "h"), (a, h, "a")):
            score = f["team_" + side + "_difficulty"]
            if type(score) is not int or not 1 <= score <= 5:
                raise ValueError("Missing official FDR")
            runs[club][f["event"] - start].append((fid, clubs[opp]["short_name"], side.upper(), score))
    if not all(any(r[i] for r in runs.values()) for i in range(6)):
        raise ValueError("Upcoming fixture calendar incomplete")
    def avg(games):
        return sum(Fraction(sum(m[3] for m in w), len(w)) for w in games) / len(games)
    candidates = [k for k, r in runs.items() if all(r)]
    if len(candidates) < 2:
        raise ValueError("Need two clubs with fixtures every week")
    first = min(candidates, key=lambda k: (avg(runs[k]), k))
    other = min((k for k in candidates if k != first),
                key=lambda k: (avg(runs[k][-2:]) - avg(runs[k][:2]), avg(runs[k][-2:]), k))
    selected = []
    for k in (first, other):
        r = runs[k]
        selected.append(dict(club=clubs[k]["short_name"], crest=clubs[k]["code"],
                             weeks=[sorted(w) for w in r], mean=float(avg(r)),
                             blocks=[float(avg(r[i:i+2])) for i in (0, 2, 4)]))
    label = updated_label(KEY)
    caption = (f"{label} • GW{start}–{weeks[-1]} | {selected[0]['club']} have the lowest average difficulty "
               f"among clubs playing every week ({selected[0]['mean']:.2f} FDR). "
               "Which transfer would you save for later? Follow @FPLVORTEXM. #FPL #FPLCommunity #FPLVortex")
    hero_options = [
        p for p in getattr(snapshot, "players", ())
        if p.get("team") == first and p.get("status") == "a"
        and type(p.get("minutes")) is int and p["minutes"] >= 450
        and snapshot.photo_code(p) and p.get("id") is not None
    ]
    hero = max(hero_options, key=lambda p: (p["minutes"], -p["id"]), default=None)
    return dict(title=TITLE, caption=caption, facts=dict(
        weeks=weeks, clubs=selected,
        hero=dict(name=snapshot.name(hero), photo=snapshot.photo_code(hero)) if hero else None,
    ))


def render(board, snapshot, path):
    verify_exact_master()
    label = updated_label(KEY)
    weeks, clubs = board["facts"]["weeks"], board["facts"]["clubs"]
    with Image.open(MASTER) as source:
        im = source.convert("RGB").resize((7680, 4320), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(im)
    def box(x,y,w,h,c):
        draw.rounded_rectangle((x,y,x+w,y+h), radius=40, fill=c)
    def text(s,x,y,w,size,color="#F4F8FC"):
        while size > 42 and draw.textlength(s,font=_font(size)) > w:
            size -= 3
        if draw.textlength(s,font=_font(size)) > w:
            raise ValueError("Rank-climb text does not fit")
        draw.text((x,y),s,anchor="lm",font=_font(size),fill=color)
    box(1515,30,4650,460,"#0B1930")
    text("SIX-GAMEWEEK RANK-CLIMB PLAN",1610,180,4440,245)
    text(f"{label}   /   GW{weeks[0]}–{weeks[-1]}   /   FIXTURE ROADMAP",1610,395,4390,110,"#73E7CA")
    box(100,535,7480,3210,"#091B30")
    hero = board["facts"].get("hero")
    portrait = None
    if hero:
        try:
            portrait = _asset(("photo", hero["photo"]))[1]
        except (ValueError, OSError):
            portrait = None  # A missing visual must not turn into an unverified substitute.
    crests = [_asset(("crest",c["crest"]))[1] for c in clubs]
    for i,(heading,action,detail) in enumerate([
        ("Set your baseline","Compare your current XI before buying.","Bank a transfer if your starters are fit."),
        ("Review the swing","Check starts, injuries and fixture changes.","Reassess transfers against your bench cover."),
        ("Recheck chip timing","Check for confirmed blanks and doubles.","Use a chip only if it helps your own squad.")]):
        x=145+i*2470
        box(x,610,2390,3010,"#15314A")
        text(f"0{i+1}   /   GW{weeks[2*i]}–{weeks[2*i+1]}",x+85,820,2200,155,"#72E9CF")
        text(heading,x+85,1110,2220,184)
        for j,c in enumerate(clubs):
            y=1350+j*820
            contain(im,crests[j],(x+85,y,190,190),crop_alpha=True)
            text(f"{c['club']}   •   {c['blocks'][i]:.2f} FDR",x+330,y+102,1930,133)
            for t in range(2):
                w=2*i+t
                fixtures=" + ".join(f"{opp} ({side})" for _,opp,side,_ in c["weeks"][w])
                text(f"GW{weeks[w]}   {fixtures}",x+100,y+342+t*170,2160,126,"#DCEBF4")
        if i == 0 and portrait is not None:
            contain(im, portrait, (x+85, 2855, 210, 210), crop_alpha=True)
            text(f"{hero['name']}  /  CLUB SPOTLIGHT",x+330, 2970,1960,98,"#AFC6D7")
        text(action,x+85,3170,2200,116,"#F9CD72")
        text(detail,x+85,3400,2200,116)
    text("Top row: lowest six-week FDR. Bottom: strongest relative finish among remaining clubs.",200,3815,7250,100)
    text("Official FPL difficulty: lower is easier. Each GW weighted equally. Clubs with blanks excluded; no rank gain guaranteed.",200,3920,7250,86)
    approved_social_footer(im)
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    meta=PngInfo(); meta.add_text("vortex_graphic_number",label)
    im.save(path,format="PNG",pnginfo=meta)
    return path
