"""Friday Fixture Watch: official FDR and separately verified VORTEX picks."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from math import isfinite
from pathlib import Path

from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from .brand_footer import MASTER, approved_social_footer, verify_exact_master
from .comparison_board import contain
from .editorial_inputs import RequiredInput, player_feed_configured, verified_player_feed
from .fpl import upcoming_deadline
from .fri_season_against import _official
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


def _minutes_history(payload, recent):
    rows = [r for r in payload["history"] if r.get("fixture") in recent]
    if len(rows) != len({r["fixture"] for r in rows}) or any(
        type(r.get("starts")) is not int or r["starts"] not in (0, 1)
        or type(r.get("minutes")) is not int or not 0 <= r["minutes"] <= 90
        for r in rows
    ):
        raise RequiredInput("Official start/minutes history cannot be verified")
    return sum(r["starts"] == 1 and r["minutes"] >= 75 for r in rows)


def _projection_rows(feed, player_id, expected, gw):
    player = feed.get("players", {}).get(str(player_id), {})
    if player.get("research_only") is True or player.get("publishable") is False:
        raise RequiredInput("Fixture Watch player projections are marked research-only")
    rows = {}
    for row in player.get("fixtures", ()):
        fid = row.get("fixture_id")
        if fid not in expected:
            continue
        points, minutes = row.get("xpts"), row.get("expected_minutes", row.get("xmins"))
        if (fid in rows or row.get("gw") != expected[fid]
                or type(points) not in (int, float) or not isfinite(points) or not 0 <= points <= 40
                or type(minutes) not in (int, float) or not isfinite(minutes) or not 0 <= minutes <= 90):
            raise RequiredInput("Fixture Watch model fixture, xPts or xMin cannot be verified")
        rows[fid] = (points, minutes)
    if rows.keys() != expected.keys():
        raise RequiredInput("Incomplete five-gameweek VORTEX projections for a regular starter")
    next_minutes = [rows[fid][1] for fid, week in expected.items() if week == gw]
    return (sum(r[0] for r in rows.values()),
            min(next_minutes) if next_minutes else 0,
            sum(rows[fid][0] for fid, week in expected.items() if week == gw))


def shortlist(snapshot, club, feed, load_history):
    recent = sorted((f for f in snapshot.fixtures if f.get("finished") is True
                     and club["id"] in (f["team_h"], f["team_a"]) and f.get("kickoff_time")),
                    key=lambda f: (f["kickoff_time"], f["id"]), reverse=True)[:5]
    if len(recent) != 5:
        raise RequiredInput("Fixture Watch needs five completed club matches for starter checks")
    recent_ids = {f["id"] for f in recent}
    players = [p for p in snapshot.players if p.get("team") == club["id"]]
    if not players or any(type(p.get("transfers_in_event")) is not int or p["transfers_in_event"] < 0
                          for p in players):
        raise RequiredInput("Official gameweek transfer-in counts are incomplete")
    transfer_counts = sorted((p["transfers_in_event"] for p in players), reverse=True)
    positions = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}
    eligible = [p for p in players if p.get("element_type") in positions
                and p.get("status") == "a" and p.get("chance_of_playing_next_round") in (None, 100)
                and type(p.get("minutes")) is int and p["minutes"] >= 225]
    with ThreadPoolExecutor(max_workers=8) as pool:
        histories = list(pool.map(load_history, (p["id"] for p in eligible)))
    expected = {match[1]: match[0] for match in club["fixtures"]}
    picks = []
    for p, history in zip(eligible, histories):
        starts = _minutes_history(history, recent_ids)
        if starts < 3:
            continue
        xpts, xmins, next_xpts = _projection_rows(feed, p["id"], expected, snapshot.gameweek())
        if xmins < 75:
            continue
        if not (p.get("web_name") and snapshot.photo_code(p)
                and type(p.get("now_cost")) is int and p["now_cost"] > 0):
            raise RequiredInput("Verified starter has missing official player-card data")
        count = p["transfers_in_event"]
        picks.append(dict(id=p["id"], name=p["web_name"], cost=snapshot.price(p),
                          role=positions[p["element_type"]], photo=snapshot.photo_code(p),
                          xpts=xpts, next_xpts=next_xpts, xmins=xmins, starts=starts,
                          transfers=count, transfer_rank=transfer_counts.index(count)+1))
    picks.sort(key=lambda p: (-p["xpts"], -p["transfers"], -p["xmins"], p["id"]))
    if len(picks) < 2:
        raise RequiredInput("Fewer than two verified 75-minute regular starters for Fixture Watch")
    return picks[:4]


def fixture_window(snapshot, now):
    gw = snapshot.gameweek()
    deadline = upcoming_deadline(snapshot)
    if deadline is None or deadline <= now:
        raise ValueError("No eligible upcoming FPL deadline")
    weeks = list(range(gw, gw + 5))
    if not set(weeks) <= {e["id"] for e in snapshot.events}:
        raise ValueError("Five official gameweeks are not available")
    return weeks, rank_clubs(snapshot, weeks)


def delivery_board(snapshot, now, *, model_payload=None, load_history=None):
    """Prefer verified projections; missing evidence never creates model picks."""
    from . import my_fpl_data
    from .local_projection import configured
    weeks, clubs = fixture_window(snapshot, now)
    edition = None if model_payload is not None or configured() else my_fpl_data.load(snapshot, now, weeks)
    if edition:
        for club in clubs:
            for field in ("attack", "defence", "overall"):
                scores = [edition["teams"][fid][f"{field}_fdr_{'home' if side == 'H' else 'away'}"]
                          for _, fid, _, side, _ in club["fixtures"]]
                club[field] = sum(scores) / len(scores)
        clubs.sort(key=lambda c: (c["overall"], c["club"]))
        for index, club in enumerate(clubs):
            if not index or club["overall"] != clubs[index-1]["overall"]:
                rank = index + 1
            club.update(rank=rank, average=f"{club['overall']:.2f}")
        lead = clubs[0]
        try:
            picks = shortlist(snapshot, lead, edition, load_history or (lambda pid: _official(f"element-summary/{pid}/")))
        except (RequiredInput, OSError, ValueError, KeyError, TypeError):
            picks = []
        advice = ("Check starts before buying " + " or ".join(
            f"{p['name']} ({p['xpts']:.1f} xPts)" for p in picks[:2]) + "."
            if picks else "Check starts and blank weeks before buying.")
        caption = (f"{updated_label(KEY)} • GW{weeks[0]}–{weeks[-1]} VORTEX estimates. "
                   f"{lead['short']} average FDR {lead['average']} "
                   f"(attack {lead['attack']:.2f}, defence {lead['defence']:.2f}). "
                   f"{advice} #FPL #FPLFixtures #FantasyPremierLeague")
        return dict(title=TITLE, caption=caption, facts=dict(
            weeks=weeks, clubs=clubs, picks=picks, tied=clubs[1]["rank"] == 1,
            advice=advice, model_version=edition["model_version"], digest=edition["digest"]))
    if model_payload is not None or player_feed_configured():
        try:
            return build(snapshot, now, model_payload=model_payload, load_history=load_history)
        except (RequiredInput, OSError):
            print("::warning::Fixture Watch player projections unavailable; using official FPL fixture ratings only.")
    weeks, clubs = fixture_window(snapshot, now)
    lead = clubs[0]
    tied = clubs[1]["rank"] == 1
    games = lead["fixtures"]
    easy = sum(rating <= 2 for _, _, _, _, rating in games)
    blanks = [week for week in weeks if not any(match[0] == week for match in games)]
    if blanks:
        advice = f"Check bench cover for the GW{blanks[0]} blank."
    else:
        tough = next((match for match in games if match[-1] >= 4), None)
        advice = (f"Check cover for {tough[2]} ({tough[3]}) in GW{tough[0]}."
                  if tough else "Check recent starts before spending a transfer.")
    caption = (f"{updated_label(KEY)} • GW{weeks[0]}–{weeks[-1]} | {lead['short']} "
               f"{'joint ' if tied else ''}lowest official FDR ({lead['average']} per match). "
               f"{easy} of {len(games)} fixtures rated 1–2. {advice} "
               "#FPL #FPLCommunity #FPLVortex")
    return {"title": TITLE, "caption": caption,
            "facts": {"weeks": weeks, "clubs": clubs, "picks": [], "tied": tied,
                      "advice": advice}}


def build(snapshot, now, *, model_payload=None, load_history=None):
    weeks, clubs = fixture_window(snapshot, now)
    gw = weeks[0]
    if model_payload is None and not player_feed_configured():
        raise RequiredInput("Friday Fixture Watch needs the verified VORTEX player projection feed")
    feed = verified_player_feed(snapshot, now, payload=model_payload)
    if (not feed.get("players") or feed.get("research_only") is True or feed.get("publishable") is False
            or "research" in str(feed.get("output_mode", "")).lower()
            or "ep_next" in str(feed["model_version"]).lower()):
        raise RequiredInput("Friday Fixture Watch needs publishable VORTEX player xPts and expected minutes")
    picks = shortlist(snapshot, clubs[0], feed, load_history or
                      (lambda pid: _official(f"element-summary/{pid}/")))
    lead = clubs[0]
    tied = clubs[1]["rank"] == 1
    qualifier = "share the easiest run" if tied else "have the easiest run"
    # Use the official scale and visible cards, never guarantee returns.
    first, second = picks[:2]
    transfer_lead = max(picks, key=lambda p: p["transfers"])
    transfer_note = (f" {transfer_lead['name']} is joint or outright top for club transfer-ins."
                     if transfer_lead["transfer_rank"] == 1
                     else f" {transfer_lead['name']} has {transfer_lead['transfers']:,} GW transfer-ins.")
    caption = (
        f"{updated_label(KEY)} • {lead['club']} {qualifier} in GW{gw}–{weeks[-1]} "
        f"by official FPL difficulty ({lead['average']}/5). 👀 "
        f"{first['name']} ({first['xpts']:.1f}) and {second['name']} ({second['xpts']:.1f}) lead our 5-GW xPts picks."
        f"{transfer_note} Who gets your transfer? 👊🏻 "
        "Follow @FPLVORTEXM for more. #FPL #FPLCommunity #FPLVortex"
    )
    return {"title": TITLE, "caption": caption,
            "facts": {"weeks": weeks, "clubs": clubs, "picks": picks, "tied": tied,
                      "model_version": feed["model_version"]}}


def render(board, snapshot, path):
    verify_exact_master()
    facts = board["facts"]
    weeks, clubs, picks = facts["weeks"], facts["clubs"][:4], facts["picks"]
    if not picks:
        clubs = facts["clubs"][:8]
    media_keys = {("crest", c["crest"]) for c in clubs} | {("photo", p["photo"]) for p in picks}
    media = {}
    if picks:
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
    model = "digest" in facts
    subtitle = "VORTEX ESTIMATES  /  FPL FIXTURE TILES" if model else "OFFICIAL FIXTURE DIFFICULTY"
    box(1510, 26, 4660, 494)
    txt("FIVE-GAMEWEEK FIXTURE WATCH", 3840, 179, 4480, 224)
    txt(f"{label}  •  GW{weeks[0]}–{weeks[-1]}  •  {subtitle}",
        3840, 404, 4460, 113, cyan)
    box(96, 534, 7488, 3224, "#0B1932", 44)
    box(110, 550, 7460, 338, panel)
    lead = clubs[0]
    if picks:
        contain(canvas, media["crest", lead["crest"]], (185, 592, 244, 240), crop_alpha=True)
    txt(lead["club"].upper() + ("  •  JOINT EASIEST" if facts["tied"] else "  •  EASIEST RUN"),
        490, 709, 5330, 170, mint, "lm")
    txt(lead["average"] + " AVG FDR", 7298, 711, 1660, 165, white, "rm")

    for i, p in enumerate(picks):
        width = 7460 // len(picks)
        x = 110 + width*i
        box(x+14, 929, width-28, 1315, panel, 38)
        contain(canvas, media["photo", p["photo"]], (x+70, 970, width-140, 850),
                bottom=True, crop_alpha=True)
        box(x+35, 1787, width-70, 291, "#234168")
        txt(p["name"].upper(), x+width/2, 1919, width-130, 158)
        txt(f"{p['role']}  •  {p['cost']}  •  {p['xpts']:.1f} 5-GW xPts",
            x+width/2, 2105, width-130, 97, mint)
        txt(f"{p['xmins']:.0f} next xMin  |  {p['transfers']:,} GW IN (#{p['transfer_rank']} club)",
            x+width/2, 2190, width-130, 73, cyan)

    offset = 0 if picks else 1400
    if not picks:
        txt(facts["advice"], 3840, 3665, 7200, 115, "#F9CD72")
    columns = [1740+1025*i for i in range(5)]
    box(110, 2315-offset, 7460, 199, "#183E59")
    txt("RUN COMPARISON", 155, 2409-offset, 1450, 105, cyan, "lm")
    for x, gw in zip(columns, weeks):
        txt(f"GW{gw}", x+485, 2409-offset, 915, 115, cyan)
    txt("AVG", 7240, 2409-offset, 560, 113, cyan)

    for index, club in enumerate(clubs):
        y = 2550 - offset + index*(308 if picks else 300)
        box(110, y, 7460, 286, panel if index % 2 == 0 else navy)
        txt(f"{club['rank']:02d}", 193, y+140, 150, 106, mint)
        if picks:
            contain(canvas, media["crest", club["crest"]], (299, y+58, 171, 171), crop_alpha=True)
        txt(club["club"] if picks else club["short"], 507, y+112, 1170, 142, white, "lm")
        detail = (f"ATT {club['attack']:.2f}   DEF {club['defence']:.2f}" if model
                  else f"{len(club['fixtures'])} matches")
        txt(detail, 511, y+214, 1140, 85, cyan, "lm")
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
    legend = "FPL  1 easiest – 5 hardest  •  H home / A away  •  Average per match"
    if model:
        legend = "FPL tiles  •  1 easy to 5 hard  /  VORTEX average per match  •  ATT attack  /  DEF defence"
    elif picks:
        legend += "  •  VORTEX xPts  •  75+ next xMin and 3 of last 5 starts lasting 75+"
    box(96, 3750, 7488, 175)
    txt(legend, 3840, 3835, 7320, 112, cyan)
    approved_social_footer(canvas)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = PngInfo()
    meta.add_text("vortex_graphic_number", label)
    canvas.save(path, format="PNG", compress_level=6, pnginfo=meta)
    return path
