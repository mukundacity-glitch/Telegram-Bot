"""Independent single-report port of Mike's FINAL_XG-5_POST Colab notebook.
Preserve notebook analytics. Only local generation; delivery belongs to the scheduler.
Source notebook: 1C4nu-7USeEuUcDAgUfIJeGWAmOBjz4Zk
Source SHA-256: a4b96ed4d86516ff268f6c7547d9c2a53e0744e86d18eeedc89d146f139bf03d
"""
import threading
_RENDER_LOCK = threading.RLock()
_OUTPUT_ROOT = None
_BOARD_LABEL = ""
import datetime as dt
import difflib
import io
import json
import re
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import pandas as pd
import requests

from PIL import Image

FPL_URL = "https://fantasy.premierleague.com/api/bootstrap-static/"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; fpl-vortex-xg/3.0)"}

import os


def _secret(name, default=""):
    return os.environ.get(name, default)


# Historical FotMob archives remain readable; live FotMob authentication is retired.

CHANNEL = "FPL VORTEX"
X_HANDLE = "@FPLVORTEXM"
YOUTUBE_HANDLE = "@FPLVORTEX"
BADGE_URLS = [  # tried in order; letter badge is used if all fail
    "https://resources.premierleague.com/premierleague/badges/100/t{code}.png",
    "https://resources.premierleague.com/premierleague/badges/70/t{code}.png",
    "https://resources.premierleague.com/premierleague/badges/50/t{code}.png",
    "https://resources.premierleague.com/premierleague/badges/t{code}.png",
    "https://resources.premierleague.com/premierleague25/badges/70/t{code}.png",
]

# (column, label, colour) - stacking order left to right
CATS_SITUATION = [
    ("regular_play", "Regular Play", "#27AE60"),
    ("free_kicks", "Free Kicks", "#8E68D6"),
    ("penalties", "Penalties", "#E56B7B"),
    ("corners", "Corners", "#3B82F6"),
    ("throw_ins", "Throw-ins", "#45B5AA"),
    ("fast_breaks", "Fast Breaks", "#F28C38"),
    ("other", "Other", "#BDBDBD"),
]
CATS_POSITION = [
    ("forwards", "Forwards", "#27AE60"),
    ("midfielders", "Midfielders", "#3B82F6"),
    ("defenders", "Defenders", "#F28C38"),
    ("goalkeepers", "Goalkeepers", "#8E68D6"),
]

UNDERSTAT_MAP = {
    "OpenPlay": "regular_play",
    "DirectFreekick": "free_kicks",
    "Penalty": "penalties",
    "FromCorner": "corners",
    "SetPiece": "other",
}
ALIASES = {  # Understat name -> FPL name (the rest is fuzzy-matched)
    "Manchester City": "Man City",
    "Manchester United": "Man Utd",
    "Newcastle United": "Newcastle",
    "Wolverhampton Wanderers": "Wolves",
    "Tottenham": "Spurs",
    "Nottingham Forest": "Nott'm Forest",
}

BG, INK, GRID = "#F4EFE4", "#111827", "#D9D2C3"
BRAND_BG, GOOD, BAD = "#0B1B3A", "#1E8E4E", "#C0392B"

FONT_BASE = "https://raw.githubusercontent.com/google/fonts/main/ofl/"
FONT_FILES = {  # Bebas Neue for the title, Poppins for everything else
    "title": "bebasneue/BebasNeue-Regular.ttf",
    "reg": "poppins/Poppins-Regular.ttf",
    "semi": "poppins/Poppins-SemiBold.ttf",
    "bold": "poppins/Poppins-Bold.ttf",
}
FONTS = {}
DEFAULT_LOGO = None  # company and PL logos are embedded in the supplied artwork

def load_fonts(font_dir):
    """Use the notebook's exact Bebas Neue/Poppins faces, licensed and bundled locally."""
    base = Path(__file__).resolve().parents[1] / "assets" / "fonts" / "notebook"
    FONTS.clear()
    for key, relative in FONT_FILES.items():
        path = base / relative
        if not path.is_file():
            raise ValueError("Required notebook font missing: " + relative)
        FONTS[key] = str(path)


X_LIMIT = 280  # Standard X post length target


def x_len(text):
    """Approximate X's weighted length: emoji and symbols count as 2."""
    return sum(2 if ord(c) >= 0x2600 else 1 for c in text)



def in_colab():
    return False

def resolve_out_dir(arg):
    if _OUTPUT_ROOT is None: raise RuntimeError("Call render() with an explicit output folder")
    p = Path(arg or _OUTPUT_ROOT).resolve()
    if p != _OUTPUT_ROOT: raise ValueError("Report output must stay in its own folder")
    p.mkdir(parents=True, exist_ok=True)
    return p
# -------------------------------------------------------------------- data --
def get_json(url, extra_headers=None, retries=4):
    """Live request with retries (the old offline archive reader is gone)."""
    last = None
    for attempt in range(retries):
        try:
            headers = dict(HEADERS)
            if extra_headers:
                headers.update(extra_headers)
            response = requests.get(url, headers=headers, timeout=30)
            if response.status_code in (429, 500, 502, 503, 504):
                raise requests.HTTPError(f"HTTP {response.status_code}")
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as error:
            if isinstance(error, requests.HTTPError) and error.response is not None and error.response.status_code in (401, 403): raise
            last = error
            time.sleep(2 ** attempt)
    raise RuntimeError(f"{url} failed after {retries} attempts: {last}")


def fpl_bootstrap():
    return _RUN_BOOT if globals().get("_RUN_BOOT") is not None else get_json(FPL_URL)


def fpl_fixtures() -> list[dict]:
    fixtures = _RUN_FIXTURES if globals().get("_RUN_FIXTURES") is not None else get_json("https://fantasy.premierleague.com/api/fixtures/")
    if not isinstance(fixtures, list):
        raise ValueError("FPL fixtures did not return a list")
    if len({fixture["id"] for fixture in fixtures}) != len(fixtures):
        raise ValueError("FPL fixtures contain duplicate match IDs")
    return fixtures


def fixture_has_ended(fixture: dict) -> bool:
    if not (fixture.get("finished") or fixture.get("finished_provisional")):
        return False
    if fixture.get("team_h_score") is None or fixture.get("team_a_score") is None:
        return False
    kickoff = fixture.get("kickoff_time")
    if not kickoff:
        return False
    kickoff_time = dt.datetime.fromisoformat(kickoff.replace("Z", "+00:00"))
    return kickoff_time <= dt.datetime.now(dt.timezone.utc)


def reporting_period(boot: dict, fixtures: list[dict]) -> dict:
    event_lookup = {int(event["id"]): event for event in boot["events"]}
    included = []
    latest = 0
    for event_id in sorted(event_lookup):
        games = [fixture for fixture in fixtures
                 if fixture.get("event") == event_id and fixture.get("kickoff_time")]  # no kickoff = postponed/TBC
        event = event_lookup[event_id]
        if not games:
            if event.get("finished") and event.get("data_checked"):
                latest = event_id
                continue
            break
        if not all(fixture_has_ended(fixture) for fixture in games):
            break
        included.extend(games)
        latest = event_id
    provisional = any(
        not event_lookup[int(fixture["event"])].get("data_checked")
        or not fixture.get("finished") for fixture in included
    )
    year = season_start_year(boot)
    return {
        "gameweek": latest,
        "range": f"GW1–GW{latest}" if latest else "No completed gameweek",
        "season": f"{year}–{str(year + 1)[2:]}",
        "fixtures": included,
        "fixture_count": len(included),
        "provisional": provisional,
        "status": "Provisional FPL data" if provisional else "FPL data checked",
        "cutoff_utc": max((fixture["kickoff_time"] for fixture in included), default=None),
        "retrieved_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "unassigned_fixtures": sum(fixture.get("event") is None for fixture in fixtures),
    }


def period_metadata(period: dict) -> dict:
    return {key: value for key, value in period.items() if key != "fixtures"}


def _validate_event_statistics(payload: dict, games: list[dict], fields: tuple[str, ...]) -> dict[int, dict]:
    records = payload.get("elements")
    if not isinstance(records, list) or not records:
        raise ValueError("FPL gameweek statistics are missing")
    records_by_id = {int(record["id"]): record for record in records}
    if len(records_by_id) != len(records):
        raise ValueError("Duplicate FPL player statistics")
    appearances = set()
    fixture_ids = {int(fixture["id"]) for fixture in games}
    for record in records:
        stats = record.get("stats", {})
        for field in fields:
            value = stats.get(field)
            if value is None or not np.isfinite(float(value)) or float(value) < 0:
                raise ValueError(f"Missing/invalid {field} for player {record['id']}")
        for explanation in record.get("explain", []):
            if int(explanation["fixture"]) not in fixture_ids:
                raise ValueError("FPL live data includes a fixture outside its gameweek")
            if any(item.get("identifier") == "minutes" and float(item.get("value", 0)) > 0
                   for item in explanation.get("stats", [])):
                appearances.add(int(explanation["fixture"]))
    if appearances != fixture_ids:
        raise ValueError("Player statistics have not arrived for every completed fixture")
    for field in ("goals_scored", "defensive_contribution"):
        if field not in fields:
            continue
        expected = {}
        for fixture in games:
            fixture_stats = fixture.get("stats", [])
            matching = [item for item in fixture_stats if item.get("identifier") == field]
            if not matching:
                total_goals = int(fixture["team_h_score"]) + int(fixture["team_a_score"])
                if field == "goals_scored":
                    own = sum(float(entry["value"]) for item in fixture_stats
                              if item.get("identifier") == "own_goals"
                              for entry in item.get("h", []) + item.get("a", []))
                    if total_goals == 0 or own == total_goals:  # 0-0, or every goal was an own goal
                        continue
                raise ValueError(f"Fixture {fixture['id']} has no {field} validation data")
            for item in matching:
                for entry in item.get("h", []) + item.get("a", []):
                    player_id = int(entry["element"])
                    expected[player_id] = expected.get(player_id, 0) + float(entry["value"])
        for player_id in set(records_by_id) | set(expected):
            record = records_by_id.get(player_id)
            actual = float(record["stats"][field]) if record else 0.0
            if actual != expected.get(player_id, 0.0):
                raise ValueError(f"Fixture/live {field} mismatch for player {player_id}")
    if "goals_scored" in fields:
        goals = sum(float(record["stats"]["goals_scored"]) for record in records)
        own_goals = sum(float(record["stats"].get("own_goals", 0)) for record in records)
        official_goals = sum(fixture["team_h_score"] + fixture["team_a_score"] for fixture in games)
        if goals + own_goals != official_goals:
            raise ValueError("FPL live goal totals have not caught up with final scores")
    if "expected_goals" in fields and sum(float(record["stats"]["expected_goals"]) for record in records) <= 0:
        raise ValueError("Completed fixtures have no published xG data")
    return records_by_id


def cumulative_player_bootstrap(boot: dict, period: dict, fields: tuple[str, ...], cache_dir: Path) -> dict:
    if not period["gameweek"]:
        raise ValueError("No complete gameweek available")
    event_ids = sorted({int(fixture["event"]) for fixture in period["fixtures"]})
    cache_dir.mkdir(parents=True, exist_ok=True)

    checked_events = {int(event["id"]) for event in boot["events"] if event.get("data_checked")}

    def fetch_event(event_id: int) -> tuple[int, dict]:
        games = [fixture for fixture in period["fixtures"] if fixture["event"] == event_id]
        cache_file = cache_dir / f"{season_start_year(boot)}_GW{event_id}.v2.json"
        if event_id in checked_events and cache_file.exists():
            try:  # only FPL-checked (final) gameweeks are ever read back from disk
                wrapper = json.loads(cache_file.read_text(encoding="utf-8"))
                if wrapper.get("data_checked") is True:
                    _validate_event_statistics(wrapper["payload"], games, fields)
                    return event_id, wrapper["payload"]
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                pass  # unreadable/invalid cache: fetch fresh below
        payload = get_json(f"https://fantasy.premierleague.com/api/event/{event_id}/live/")
        _validate_event_statistics(payload, games, fields)
        if event_id in checked_events:
            try:
                temporary = cache_file.with_suffix(".tmp")
                temporary.write_text(json.dumps({"data_checked": True, "payload": payload}), encoding="utf-8")
                temporary.replace(cache_file)
            except OSError:
                pass
        return event_id, payload

    totals = {int(player["id"]): {field: 0.0 for field in fields} for player in boot["elements"]}
    with ThreadPoolExecutor(max_workers=4) as executor:
        for event_id, payload in executor.map(fetch_event, event_ids):
            for record in payload["elements"]:
                player_totals = totals.get(int(record["id"]))
                if player_totals is None:
                    if any(float(record["stats"][field]) > 0 for field in fields):
                        raise ValueError(f"Historical player {record['id']} missing from bootstrap")
                    continue
                for field in fields:
                    player_totals[field] += float(record["stats"][field])
    limited_boot = dict(boot)
    limited_boot["elements"] = [dict(player, **totals[int(player["id"])]) for player in boot["elements"]]
    limited_boot["report_period"] = period_metadata(period)
    return limited_boot


def _save_report_metadata(path: Path, period: dict, figures: dict) -> None:
    metadata = dict(period_metadata(period), **figures)
    path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _fit_x_caption(candidates: list[str]) -> str:
    for candidate in candidates:
        if x_len(candidate) <= X_LIMIT:
            return candidate
    raise ValueError("The data-driven caption exceeds X's 280-character limit")


def season_start_year(boot):
    return int(boot["events"][0]["deadline_time"][:4])


def teams_table(boot):
    return pd.DataFrame(boot["teams"])[["id", "code", "name", "short_name"]]


def mix_fpl_position(boot):
    """Team xG by position, plus xG total, goals and top contributor."""
    el = pd.DataFrame(boot["elements"])
    el["xg"] = pd.to_numeric(el["expected_goals"], errors="coerce").fillna(0.0)
    el["goals"] = pd.to_numeric(el["goals_scored"], errors="coerce").fillna(0.0)
    piv = el.pivot_table(index="team", columns="element_type", values="xg",
                         aggfunc="sum", fill_value=0.0)
    for t in (1, 2, 3, 4):
        if t not in piv.columns:
            piv[t] = 0.0
    piv = piv.rename(columns={1: "goalkeepers", 2: "defenders",
                              3: "midfielders", 4: "forwards"})
    agg = el.groupby("team").agg(xg_total=("xg", "sum"), goals=("goals", "sum"))
    top = (el.sort_values("xg", ascending=False).groupby("team").head(1)
           .set_index("team"))
    piv = piv.join(agg)
    piv["top_player"] = top["web_name"]
    piv["top_share"] = (top["xg"] / piv["xg_total"].replace(0, np.nan) * 100).fillna(0)
    teams = teams_table(boot).set_index("id")
    piv.insert(0, "team", teams.loc[piv.index, "name"].values)
    return piv.reset_index(drop=True), CATS_POSITION


def _match_fpl_name(name, fpl_names):
    if name in ALIASES and ALIASES[name] in fpl_names:
        return ALIASES[name]
    if name in fpl_names:
        return name
    m = difflib.get_close_matches(name, fpl_names, n=1, cutoff=0.6)
    return m[0] if m else None


def mix_understat(boot):
    season = season_start_year(boot)
    xhr = {"X-Requested-With": "XMLHttpRequest"}
    league = get_json(f"https://understat.com/getLeagueData/EPL/{season}", xhr)
    names = [t["title"] for t in league["teams"].values()]
    fpl_names = teams_table(boot)["name"].tolist()
    rows, unmatched = [], []
    for n in names:
        fpl_name = _match_fpl_name(n, fpl_names)
        if fpl_name is None:
            unmatched.append(n)
            continue
        data = get_json(
            f"https://understat.com/getTeamData/{n.replace(' ', '_')}/{season}", xhr)
        sit = data["statistics"]["situation"]
        row = {"team": fpl_name}
        for k, col in UNDERSTAT_MAP.items():
            row[col] = float(sit.get(k, {}).get("xG", 0) or 0)
        rows.append(row)
    if unmatched:
        raise RuntimeError(f"Could not match Understat teams to FPL names: "
                           f"{unmatched}. Add them to ALIASES.")
    return pd.DataFrame(rows), CATS_SITUATION


def prepare(df, cats, sort="xg"):
    df = df.copy()
    cols_all = [c[0] for c in cats]
    for c in cols_all:
        if c not in df.columns:
            df[c] = 0.0
    extra = [c for c in df.columns if c not in cols_all + ["team"]]
    df[cols_all] = df[cols_all].fillna(0).astype(float)
    cats = [c for c in cats if df[c[0]].sum() > 0]
    if not cats:
        raise ValueError("All xG categories are zero; nothing to chart yet.")
    cols = [c[0] for c in cats]
    total = df[cols].sum(axis=1)
    shares = df[cols].div(total.replace(0, np.nan), axis=0).fillna(0) * 100
    shares.insert(0, "team", df["team"].values)
    for c in extra:
        shares[c] = df[c].values
    has_extra = {"xg_total", "goals"}.issubset(shares.columns)
    if has_extra:
        shares["diff"] = shares["goals"] - shares["xg_total"]
    key = cols[0]
    if has_extra and sort == "xg":
        key = "xg_total"
    elif has_extra and sort == "diff":
        key = "diff"
    shares = shares.sort_values(key, ascending=False).reset_index(drop=True)
    return shares, cats


# ------------------------------------------------------------------ badges --
def fetch_logo(code, cache_dir):
    """Use only club-code-matched official crests. Reject corrupt cache entries."""
    cache = Path(cache_dir); cache.mkdir(parents=True, exist_ok=True)
    f = cache / f"t{code}.png"
    def decode(data):
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            if image.width < 10 or image.height < 10:
                raise ValueError('Invalid crest dimensions')
            return np.asarray(image.convert('RGBA')).copy()
    if f.exists():
        try: return decode(f.read_bytes())
        except (OSError, ValueError): f.unlink(missing_ok=True)
    if type(code) is int or str(code).isdigit():
        bundled = Path(__file__).resolve().parents[1] / ".fpl-reports" / "assets" / "crests" / "official" / f"t{int(code)}.png"
        if bundled.is_file():
            try: return decode(bundled.read_bytes())
            except (OSError, ValueError): pass
    for url in BADGE_URLS:
        try:
            response = requests.get(url.format(code=code), headers=HEADERS, timeout=(5, 12))
            response.raise_for_status()
            pixels = decode(response.content)
            # Atomic cache replacement; no invalid files left behind.
            tmp = f.with_suffix('.pending.png'); Image.fromarray(pixels).save(tmp, 'PNG'); tmp.replace(f)
            return pixels
        except (requests.RequestException, OSError, ValueError):
            continue
    print(f'Club crest unavailable: official code {code}; no substituted logo.')
    return None


def load_logos(boot, cache_dir):
    teams = list(teams_table(boot).itertuples(index=False))
    with ThreadPoolExecutor(max_workers=6) as pool:
        logos = list(pool.map(lambda row: fetch_logo(row.code, cache_dir), teams))
    result = {row.name: crest for row, crest in zip(teams, logos)}
    missing = [name for name, crest in result.items() if crest is None]
    if missing: raise ValueError('Missing official club crests: ' + ', '.join(missing))
    return result


# ------------------------------------------------------------ headshots / UI --
PLAYER_PHOTO_URLS = (
    "https://resources.premierleague.com/premierleague25/photos/players/110x140/{code}.png",
    "https://resources.premierleague.com/premierleague/photos/players/110x140/p{code}.png",
)


def top_three_by_team(boot, metric="expected_goals"):
    """Preserves player identity from FPL bootstrap rather than matching on names."""
    elements = pd.DataFrame(boot["elements"]).copy()
    if metric not in elements.columns:
        raise ValueError(f"FPL bootstrap has no {metric!r} column")
    elements["metric"] = pd.to_numeric(elements[metric], errors="coerce").fillna(0.0)
    elements = elements[elements["element_type"].isin((2, 3, 4))].copy()
    elements = elements.sort_values(["metric", "id"], ascending=[False, True])
    by_id = teams_table(boot).set_index("id")["name"].to_dict()
    role_names = {1: "goalkeepers", 2: "defenders", 3: "midfielders", 4: "forwards"}
    result = {}
    for team_id, group in elements.groupby("team", sort=False):
        result[by_id[int(team_id)]] = [
            {"id": int(rec.id), "name": str(rec.web_name), "price": getattr(rec, "now_cost", None), "own": getattr(rec, "selected_by_percent", None), "value": float(rec.metric),
             "code": str(getattr(rec, "code", "")),
             "photo": str(getattr(rec, "photo", "")),
             "role": role_names[int(rec.element_type)]}
            for rec in group.head(3).itertuples(index=False)
        ]
    return result


def fetch_player_photo(player, cache_dir):
    image_code = re.sub(r"\.(?:png|jpg|jpeg)$", "", player.get("photo", ""), flags=re.I)
    if not image_code.isdigit():
        image_code = str(player.get("code", ""))
    if not image_code.isdigit():
        return None
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = cache_dir / f"player_{image_code}.png"
    if cached.exists():
        try:
            return np.asarray(Image.open(cached).convert("RGBA"))
        except (OSError, ValueError):
            cached.unlink(missing_ok=True)
    for pattern in PLAYER_PHOTO_URLS:
        try:
            response = requests.get(pattern.format(code=image_code), headers=HEADERS, timeout=9)
            response.raise_for_status()
            if not response.headers.get("content-type", "").lower().startswith("image/"):
                continue
            with Image.open(io.BytesIO(response.content)) as image:
                rgba = image.convert("RGBA")
                rgba.save(cached)
                return np.asarray(rgba)
        except (OSError, ValueError, requests.RequestException):
            continue
    return None


def load_player_photos(top_players, cache_dir, workers=10):
    players = {str(p.get("photo") or p.get("code")): p
               for team in top_players.values() for p in team}
    photographs = {}
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(fetch_player_photo, p, cache_dir): key
                   for key, p in players.items()}
        for future in as_completed(futures):
            key = futures[future]
            try:
                photographs[key] = future.result()
            except Exception as exc:
                print(f"Portrait unavailable for {key}: {exc}")
                photographs[key] = None
    loaded = sum(picture is not None for picture in photographs.values())
    print(f"Player portraits cached/loaded: {loaded}/{len(players)}; missing ones use initials.")
    return photographs


def crop_headshot(array):
    if array is None:
        return None
    h, w = array.shape[:2]
    x0 = int(w * 0.16)
    x1 = int(w * 0.84)
    y0 = int(h * 0.02)
    y1 = int(h * 0.58)
    if x1 <= x0 or y1 <= y0:
        return array
    return array[y0:y1, x0:x1]


def parse(argv=None):
    import argparse
    p = argparse.ArgumentParser(description="FPL VORTEX xG mix chart")
    p.add_argument("--source", choices=["fpl", "understat", "csv"], default="fpl")
    p.add_argument("--csv")
    p.add_argument("--csv-source", default="Opta")
    p.add_argument("--sort", choices=["xg", "share", "diff"], default="xg",
                   help="xg = total xG, share = first category share, diff = G-xG")
    p.add_argument("--channel", default=CHANNEL)
    p.add_argument("--logo", default=DEFAULT_LOGO,
                   help="Drive link / file id / local path, or 'none'")
    p.add_argument("--out-dir", default=None, help="folder (default: Drive in Colab)")
    p.add_argument("--no-logos", action="store_true")
    p.add_argument("--no-photos", action="store_true", help="skip player photo downloads")
    args, _ = p.parse_known_args(argv)  # ignores Colab's hidden -f argument
    return args


# ============================ HTML REPORT ENGINE (1 page per report) ============================
import base64
import math
import shutil
import subprocess
import sys
from html import escape as html_escape
from typing import Any
from PIL.PngImagePlugin import PngInfo

def clear_report_folder(out_dir: Path | str) -> None:
    report_dir = Path(out_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    # Keep the last full-page report until its replacement is generated.
    for old_name in ("1A.png", "1B.png", "1A.txt", "1B.txt"):
        old_path = report_dir / old_name
        if old_path.is_file() and not old_path.is_symlink():
            old_path.unlink()


def _output_paths(out_dir):
    return {"1": Path(out_dir) / "1.png"}


def _text_paths(out_dir):
    return {"1": Path(out_dir) / "1.txt"}

def _save_text(path, text):
    path = Path(path)
    path.write_text(text, encoding="utf-8")
    return path
def generate_xg_bundle(args):
    root_dir = resolve_out_dir(args.out_dir)
    out_dir = root_dir / "xG"
    asset_dir = root_dir / "_assets"
    clear_report_folder(out_dir)

    boot = fpl_bootstrap()
    period = reporting_period(boot, fpl_fixtures())
    gw = period["gameweek"]
    if gw == 0:
        print("No finished gameweek yet - nothing to chart.")
        return None

    period_boot = boot
    if args.source == "fpl":
        period_boot = cumulative_player_bootstrap(
            boot, period, ("minutes", "expected_goals", "goals_scored"), asset_dir / "fpl_event_data")
        df, cats = mix_fpl_position(period_boot)
        team_names_by_id = teams_table(boot).set_index("id")["name"].to_dict()
        official_goals = {name: 0 for name in team_names_by_id.values()}
        for fixture in period["fixtures"]:
            official_goals[team_names_by_id[int(fixture["team_h"])]] += int(fixture["team_h_score"])
            official_goals[team_names_by_id[int(fixture["team_a"])]] += int(fixture["team_a_score"])
        df["goals"] = df["team"].map(official_goals).astype(float)  # official, incl. own goals
        title, what, src = ("Who Creates Each Team's xG", "Cumulative team xG share by player position", "FPL API")
    elif args.source == "understat":
        df, cats = mix_understat(boot)
        title, what, src = ("How Teams Create xG", "Cumulative share of total xG by situation", "Understat")
    else:
        if not args.csv:
            raise SystemExit("--source csv needs --csv FILE")
        df, cats = pd.read_csv(args.csv), CATS_SITUATION
        title, what, src = ("How Teams Create xG", "Cumulative share of total xG by situation", args.csv_source)

    shares, cats = prepare(df, cats, args.sort)
    if len(shares) != len(boot["teams"]) or shares["team"].nunique() != len(boot["teams"]):
        raise ValueError("xG must contain every Premier League club exactly once")

    team_info = teams_table(boot)
    short = dict(zip(team_info["name"], team_info["short_name"]))
    logos = {} if args.no_logos else load_logos(boot, asset_dir / "badges")
    players = top_three_by_team(period_boot, "expected_goals")
    photos = {}  # Player portraits intentionally disabled
    load_fonts(asset_dir / "fonts")
    brand_logo = resolve_logo(args.logo, asset_dir)

    display_range = period["range"] if args.source == "fpl" else "Source season totals; cutoff unverified"
    subtitle_base = f"{what} | Premier League {period['season']} | {display_range}"
    if args.source == "fpl" and period["provisional"]:
        subtitle_base += " | Provisional"
    footer = f"{args.channel} | {src} | {display_range} | {dt.date.today():%d.%m.%Y}"
    note = ("Expected goals measure chance quality. xG is credited to each player's current club; "
            "goals are official team goals." if args.source == "fpl"
            else "Expected goals measure chance quality.")

    outputs = _output_paths(out_dir)
    texts = _text_paths(out_dir)

    _draw_ranked_chart(shares, cats, title, subtitle_base, footer, str(outputs['1']), logos, short,
                       args.channel, brand_logo, note, players, photos, mode="xg", layout="1", rank_offset=0)
    if args.source == "fpl":
        caption = _xg_post_for_section(shares, gw, args.channel, "All 20 teams", period["season"], period["provisional"])
    else:
        caption = _fit_x_caption([
            f"{args.channel} | Premier League xG {period['season']}\n"
            f"{src} season totals; the source's gameweek cutoff is unverified.\n"
            "Expected goals describe chance quality for Fantasy Premier League.\n#FPL #ExpectedGoals #PremierLeague"
        ])
    _save_text(texts['1'], caption)
    _save_report_metadata(out_dir / "1.metadata.json", period, {
        "report": "xG", "team_count": len(shares), "source": src,
        "source_cutoff_verified": args.source == "fpl",
        "total_xg": float(shares["xg_total"].sum()) if "xg_total" in shares else None,
        "total_goals": float(shares["goals"].sum()) if "goals" in shares else None,
    })
    clear_report_folder(out_dir)
    print(f"xG: {display_range}, {period['fixture_count']} FPL fixtures; {period['status']}.")

    return outputs


def main(argv=None):
    return generate_xg_bundle(parse(argv))
# DEFCON · one full-page 20-team report

def defcon_team_data(boot):
    players = pd.DataFrame(boot["elements"]).copy()
    if "element_type" not in players or "minutes" not in players:
        raise ValueError("Required FPL player fields are missing")
    outfield = players[players["element_type"].isin((2, 3, 4))].copy()
    explicit = pd.to_numeric(outfield.get("defensive_contribution", pd.Series(dtype=float)), errors="coerce")
    if len(explicit) == len(outfield) and explicit.notna().any():
        outfield["defcon_actions"] = explicit.fillna(0)
        provenance = "FPL defensive_contribution season actions"
    else:
        needed = {"clearances_blocks_interceptions", "tackles", "recoveries"}
        if not needed.issubset(outfield.columns):
            raise ValueError("No FPL DEFCON action data in bootstrap. Check API fields before publishing.")
        cbi = pd.to_numeric(outfield["clearances_blocks_interceptions"], errors="coerce").fillna(0)
        tackles = pd.to_numeric(outfield["tackles"], errors="coerce").fillna(0)
        recoveries = pd.to_numeric(outfield["recoveries"], errors="coerce").fillna(0)
        outfield["defcon_actions"] = cbi + tackles + np.where(outfield["element_type"].isin([3, 4]), recoveries, 0)
        provenance = "FPL CBI + tackles (+ recoveries for MID/FWD)"
    outfield["mins"] = pd.to_numeric(outfield["minutes"], errors="coerce").fillna(0)
    position_names = {2: "defenders", 3: "midfielders", 4: "forwards"}
    outfield["category"] = outfield["element_type"].map(position_names)
    totals = outfield.pivot_table(index="team", columns="category", values="defcon_actions", aggfunc="sum", fill_value=0)
    for position in position_names.values():
        if position not in totals:
            totals[position] = 0.0
    totals = totals[list(position_names.values())].copy()
    totals["actions"] = totals.sum(axis=1)
    totals["minutes"] = outfield.groupby("team")["mins"].sum()
    totals["actions90"] = (totals["actions"] * 90 / totals["minutes"].replace(0, np.nan)).fillna(0)
    names = teams_table(boot).set_index("id")["name"]
    totals.insert(0, "team", names.reindex(totals.index).values)
    team_players = {}
    sorted_players = outfield.sort_values(["defcon_actions", "id"], ascending=[False, True])
    for team_id, group in sorted_players.groupby("team", sort=False):
        team_players[names.loc[team_id]] = [
            {"id": int(rec.id), "name": str(rec.web_name), "price": getattr(rec, "now_cost", None), "own": getattr(rec, "selected_by_percent", None), "value": float(rec.defcon_actions),
             "code": str(getattr(rec, "code", "")), "photo": str(getattr(rec, "photo", "")),
             "role": position_names[int(rec.element_type)]}
            for rec in group.head(3).itertuples(index=False)
        ]
    columns = [("defenders", "DEF", "#27AE60"), ("midfielders", "MID", "#3B82F6"), ("forwards", "FWD", "#F28C38")]
    return totals.reset_index(drop=True), columns, team_players, provenance


def defcon_main(argv=None):
    args = parse(argv)
    root_dir = resolve_out_dir(args.out_dir)
    out_dir = root_dir / "DEFCON"
    asset_dir = root_dir / "_assets"
    clear_report_folder(out_dir)

    boot = fpl_bootstrap()
    period = reporting_period(boot, fpl_fixtures())
    gw = period["gameweek"]
    if gw == 0:
        print("No completed gameweek; DEFCON not generated.")
        return None

    period_boot = cumulative_player_bootstrap(
        boot, period, ("minutes", "defensive_contribution", "goals_scored"), asset_dir / "fpl_event_data")
    stats, categories, top_players, provenance = defcon_team_data(period_boot)
    shares, cats = prepare(stats, categories, sort="share")
    shares = shares.sort_values("actions", ascending=False).reset_index(drop=True)
    if len(shares) != len(boot["teams"]) or shares["team"].nunique() != len(boot["teams"]):
        raise ValueError("DEFCON must contain every Premier League club exactly once")

    team_info = teams_table(boot)
    short = dict(zip(team_info["name"], team_info["short_name"]))
    badges = {} if args.no_logos else load_logos(boot, asset_dir / "badges")
    pictures = {}  # Player portraits intentionally disabled
    load_fonts(asset_dir / "fonts")
    logo = resolve_logo(args.logo, asset_dir)

    season = period["season"]
    subtitle_base = f"Cumulative team defensive actions by position | Premier League {season} | GW1–GW{gw}"
    footer = f"FPL action data | {period['range']} | {period['status']} | {dt.date.today():%d.%m.%Y}"
    subtitle_base += " | Provisional" if period["provisional"] else ""
    note = "DEFCON actions, not FPL points. /90 uses summed outfield player-minutes; actions credited to current clubs."

    outputs = _output_paths(out_dir)
    texts = _text_paths(out_dir)

    _draw_ranked_chart(shares, cats, "THE DEFCON REPORT", subtitle_base, footer, str(outputs['1']),
                       badges, short, args.channel, logo, note, top_players, pictures,
                       mode="defcon", layout="1", rank_offset=0)
    _save_text(texts['1'], _defcon_post_for_section(
        shares, gw, args.channel, "All 20 teams", season, top_players, period["provisional"]))
    _save_report_metadata(out_dir / "1.metadata.json", period, {
        "report": "DEFCON", "total_actions": float(shares["actions"].sum()),
        "total_player_minutes": float(shares["minutes"].sum()),
        "team_count": len(shares), "method": provenance,
    })
    clear_report_folder(out_dir)
    print(f"DEFCON: {period['range']}, {period['fixture_count']} fixtures; {period['status']}.")

    return outputs

# GAME_STATE: FPL-verified, FotMob-derived goal timelines with a permanent local event archive.
import html as html_lib
import itertools
import tempfile

FOTMOB_API = "https://www.fotmob.com/api/data"
FOTMOB_LEAGUE_ID = 47
FOTMOB_TEAM_ALIASES = {
    "Manchester City": "Man City", "Manchester United": "Man Utd",
    "Newcastle United": "Newcastle", "Wolverhampton Wanderers": "Wolves",
    "Tottenham Hotspur": "Spurs", "Tottenham": "Spurs",
    "Nottingham Forest": "Nott'm Forest", "Brighton and Hove Albion": "Brighton",
    "Brighton & Hove Albion": "Brighton", "West Ham United": "West Ham",
    "AFC Bournemouth": "Bournemouth", "Leeds United": "Leeds",
    "Sunderland AFC": "Sunderland", "Leicester City": "Leicester",
    "Crystal Palace FC": "Crystal Palace", "Fulham FC": "Fulham",
    "Coventry City": "Coventry", "Ipswich Town": "Ipswich",
    "Manchester Utd": "Man Utd", "Man United": "Man Utd", "Newcastle Utd": "Newcastle",
    "Nott'ham Forest": "Nott'm Forest", "Wolves": "Wolves", "Spurs": "Spurs",
}


def _fotmob_team_normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def _fotmob_name_map(boot: dict) -> dict[str, str]:
    official = teams_table(boot)["name"].tolist()
    name_map = {_fotmob_team_normalize(name): name for name in official}
    for alias, canonical in FOTMOB_TEAM_ALIASES.items():
        if canonical in official:
            name_map[_fotmob_team_normalize(alias)] = canonical
    return name_map


def _fotmob_team_name(raw: Any, mapping: dict[str, str]) -> str:
    if isinstance(raw, dict):
        candidates = [raw.get(key) for key in ("name", "longName", "shortName") if raw.get(key)]
    else:
        candidates = [raw]
    for candidate in candidates:
        name = mapping.get(_fotmob_team_normalize(str(candidate)))
        if name:
            return name
    # Fallback for newly promoted clubs / renamed clubs: unique contains-match, then close match.
    official = sorted(set(mapping.values()))
    normalized = {name: _fotmob_team_normalize(name) for name in official}
    for candidate in candidates:
        key = _fotmob_team_normalize(str(candidate))
        if len(key) < 5:
            continue
        hits = [name for name, norm in normalized.items()
                if len(norm) >= 5 and (norm in key or key in norm)]
        if len(hits) != 1:
            close = difflib.get_close_matches(key, list(normalized.values()), n=2, cutoff=0.88)
            hits = [name for name, norm in normalized.items() if norm in close] if len(close) == 1 else []
        if len(hits) == 1:
            print(f"FotMob team name {candidate!r} matched to {hits[0]!r} automatically.")
            mapping[key] = hits[0]
            return hits[0]
    raise ValueError(f"Unknown FotMob team {raw!r}; revise FOTMOB_TEAM_ALIASES")


def _fotmob_fetch(path: str, params: dict[str, str]) -> dict:
    raise RuntimeError("Live FotMob requests are disabled; use verified ESPN match data.")


def _fotmob_utc(value: str) -> dt.datetime:
    if not value:
        raise ValueError("Missing UTC kickoff")
    parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Kickoff must contain a timezone")
    return parsed.astimezone(dt.timezone.utc)


def _finished_fpl_fixtures(boot: dict, gw: int, fixtures: list[dict] | None = None) -> list[dict]:
    fixtures = fixtures if fixtures is not None else fpl_fixtures()
    selected = [fixture for fixture in fixtures if fixture.get("event") is not None
                and fixture.get("kickoff_time") and 1 <= int(fixture["event"]) <= gw]
    if not selected or any(not fixture_has_ended(fixture) for fixture in selected):
        raise ValueError(f"GW1–GW{gw} still contains unfinished fixtures")
    return selected


def _fotmob_day_matches(date: dt.date, day_cache: dict[str, list[dict]]) -> list[dict]:
    key = date.strftime("%Y%m%d")
    if key not in day_cache:
        payload = _fotmob_fetch("/matches", {"date": key})
        result = []
        for league in payload.get("leagues", []):
            if not isinstance(league, dict):
                continue
            if str(league.get("id", league.get("primaryId", ""))) != str(FOTMOB_LEAGUE_ID):
                continue
            result.extend(item for item in league.get("matches", []) if isinstance(item, dict))
        day_cache[key] = result
    return day_cache[key]


def _fotmob_find_match(fixture: dict, home: str, away: str,
                       expected: tuple[int, int], names: dict[str, str],
                       day_cache: dict[str, list[dict]]) -> str:
    kickoff = _fotmob_utc(fixture["kickoff_time"])
    possible: dict[str, dict] = {}
    for shift in (-1, 0, 1):
        for match in _fotmob_day_matches((kickoff + dt.timedelta(days=shift)).date(), day_cache):
            if not match.get("id"):
                continue
            try:
                if (_fotmob_team_name(match.get("home", {}), names),
                        _fotmob_team_name(match.get("away", {}), names)) != (home, away):
                    continue
                if (int(match["home"]["score"]), int(match["away"]["score"])) != expected:
                    continue
                if not match.get("status", {}).get("finished"):
                    continue
                possible[str(match["id"])] = match
            except (ValueError, TypeError, KeyError):
                continue
    if len(possible) != 1:
        raise ValueError(f"FotMob fixture lookup matched {len(possible)} entries for {home} vs {away}")
    return next(iter(possible))


def _fotmob_goal_minute(event: dict) -> float:
    raw = event.get("timeStr", event.get("time"))
    if raw is None:
        raw = event.get("time")
    if isinstance(raw, str):
        stripped = raw.strip().replace("’", "'").replace("′", "'").rstrip("'")
        found = re.fullmatch(r"(\d+)(?:\s*\+\s*(\d+))?", stripped)
        if not found:
            raise ValueError(f"Unknown FotMob goal time format: {raw!r}")
        # Added-time goals belong to their half's regulation boundary.
        minute = float(int(found.group(1)))
    elif isinstance(raw, (int, float)):
        minute = float(raw)
    else:
        raise ValueError(f"Unknown FotMob goal minute: {raw!r}")
    if not np.isfinite(minute) or minute < 0:
        raise ValueError("Negative or invalid goal minute")
    return min(90.0, minute)


def _fotmob_parse_verified_goals(details: dict, expected: tuple[int, int]) -> list[dict]:
    """Accepts FotMob scores given either BEFORE or AFTER each goal; own goals are
    attributed from the score progression, never from the scorer's club."""
    container = details.get("content", {}).get("matchFacts", {}).get("events", {})
    events = container.get("events", []) if isinstance(container, dict) else []
    if not isinstance(events, list):
        raise ValueError("FotMob goals are not an event list")
    goals = [e for e in events if isinstance(e, dict)
             and str(e.get("type", "")).lower() in ("goal", "owngoal", "own goal")
             and e.get("isPenaltyShootoutEvent") is not True]
    if len(goals) != sum(expected):
        raise ValueError(f"FotMob has {len(goals)} events, but FPL score needs {sum(expected)} goals")
    if not goals:
        return []
    if any(e.get("homeScore") is None or e.get("awayScore") is None for e in goals):
        raise ValueError("FotMob does not provide scores for all goals")
    goals = sorted(goals, key=lambda e: int(e["homeScore"]) + int(e["awayScore"]))
    scores = [(int(e["homeScore"]), int(e["awayScore"])) for e in goals]
    sums = [a + b for a, b in scores]
    if sums == list(range(0, len(goals))):
        following_states = scores[1:] + [expected]      # scores are BEFORE each goal
        before = True
    elif sums == list(range(1, len(goals) + 1)):
        following_states = scores                        # scores are AFTER each goal
        before = False
    else:
        raise ValueError("FotMob goal score sequence is neither before- nor after-goal")
    verified, current = [], (0, 0)
    for index, (goal, following) in enumerate(zip(goals, following_states)):
        if before and scores[index] != current:
            raise ValueError(f"FotMob inconsistent goal score sequence at event {index}")
        delta = (following[0] - current[0], following[1] - current[1])
        if delta not in ((1, 0), (0, 1)):
            raise ValueError(f"Invalid FotMob score transition: {current} -> {following}")
        verified.append({"minute": _fotmob_goal_minute(goal), "side": "h" if delta == (1, 0) else "a",
                         "own_goal": bool(goal.get("ownGoal")),
                         "event_id": str(goal.get("eventId", "")),
                         "source_time": str(goal.get("timeStr", goal.get("time", "")))})
        current = following
    if current != expected:
        raise ValueError("FotMob goals do not reconcile to official FPL score")
    if any(verified[i]["minute"] > verified[i + 1]["minute"] for i in range(len(verified) - 1)):
        raise ValueError("FotMob chronological goal minutes contradict score progression")
    return verified


def _timeline_from_verified_goals(goals: list[dict], expected: tuple[int, int]) -> dict[str, float]:
    if (sum(goal["side"] == "h" for goal in goals),
            sum(goal["side"] == "a" for goal in goals)) != expected:
        raise ValueError("Archived goal totals do not match FPL score")
    totals = {"winning": 0.0, "drawing": 0.0, "losing": 0.0}
    home_score = away_score = 0
    previous = 0.0
    for goal in goals:
        minute = float(goal["minute"])
        if not np.isfinite(minute) or not previous <= minute <= 90:
            raise ValueError("Archived goals are not chronological within regulation")
        state = "winning" if home_score > away_score else "losing" if home_score < away_score else "drawing"
        totals[state] += minute - previous
        if goal["side"] == "h":
            home_score += 1
        elif goal["side"] == "a":
            away_score += 1
        else:
            raise ValueError("Invalid archived scoring side")
        previous = minute
    state = "winning" if home_score > away_score else "losing" if home_score < away_score else "drawing"
    totals[state] += 90.0 - previous
    if abs(sum(totals.values()) - 90.0) > 1e-7:
        raise ValueError("Goal states did not total 90 minutes")
    return totals


GOAL_SOURCES = ("ESPN", "Understat", "FBref")
ARCHIVED_GOAL_SOURCES = (*GOAL_SOURCES, "FotMob")
ESPN_API = "https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1"
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0 Safari/537.36")


def _goal_source_order() -> list[str]:
    """Prefer ESPN, then existing verified non-FotMob fallbacks. Ignore retired provider overrides."""
    wanted = [item.strip() for item in _secret("GOAL_SOURCE_ORDER", "").split(",") if item.strip()]
    order = [source for item in wanted for source in GOAL_SOURCES if source.lower() == item.lower()]
    return list(dict.fromkeys(["ESPN"] + order + list(GOAL_SOURCES)))


def _minute_from_text(raw: Any) -> float:
    text = str(raw).strip().replace("’", "'").replace("′", "'")
    found = re.search(r"(\d+)(?:\s*'?\s*\+\s*(\d+))?", text)
    if not found:
        raise ValueError(f"Unknown goal time format: {raw!r}")
    return float(min(int(found.group(1)), 90))  # stoppage time folds into the half/regulation boundary


def _resolve_goal_sides(items: list[dict], expected: tuple[int, int]) -> list[dict]:
    """items: [{'minute', 'side': 'h'|'a'|None, 'own': bool}]. Own-goal sides are not trusted from the
    source: they are chosen so the totals equal the official FPL score (must be unambiguous)."""
    if len(items) != sum(expected):
        raise ValueError(f"source lists {len(items)} goals, FPL score needs {sum(expected)}")
    fixed = [g for g in items if not g["own"]]
    own = [g for g in items if g["own"]]
    if len(own) > 4:
        raise ValueError("too many own goals to attribute")
    if any(g["side"] not in ("h", "a") for g in fixed):
        raise ValueError("a goal has no team side")
    base_h = sum(g["side"] == "h" for g in fixed)
    base_a = sum(g["side"] == "a" for g in fixed)
    solutions = [combo for combo in itertools.product("ha", repeat=len(own))
                 if (base_h + combo.count("h"), base_a + combo.count("a")) == expected]
    if not solutions:
        raise ValueError("goal sides do not reconcile to the FPL score")
    if len(solutions) > 1:
        guess = tuple(g.get("side") for g in own)
        if guess not in solutions:
            raise ValueError("own-goal attribution is ambiguous")
        solutions = [guess]
    chosen = dict(zip(map(id, own), solutions[0]))
    return [{"minute": float(g["minute"]), "side": chosen[id(g)] if g["own"] else g["side"],
             "own_goal": bool(g["own"])} for g in sorted(items, key=lambda goal: goal["minute"])]


# ------------------------------------------------------------------ 1 · ESPN
def _espn_get(path: str, params: dict[str, str]) -> dict:
    response = requests.get(ESPN_API + path, params=params, headers=HEADERS, timeout=30)
    if response.status_code in (403, 429, 500, 502, 503, 504):
        raise RuntimeError(f"ESPN HTTP {response.status_code}")
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("Invalid ESPN JSON")
    return payload


def _espn_events_for_day(date: dt.date, ctx: dict) -> list[dict]:
    key = f"espn:{date:%Y%m%d}"
    if key not in ctx:
        payload = _espn_get("/scoreboard", {"dates": f"{date:%Y%m%d}", "limit": "100"})
        ctx[key] = [event for event in payload.get("events", []) if isinstance(event, dict)]
    return ctx[key]


def _espn_sides(event: dict):
    competition = (event.get("competitions") or [{}])[0]
    sides = {str(c.get("homeAway")): c for c in competition.get("competitors", []) if isinstance(c, dict)}
    if set(sides) != {"home", "away"}:
        raise ValueError("ESPN event has no home/away competitors")
    return competition, sides["home"], sides["away"]


def _espn_team(competitor: dict, names: dict[str, str]) -> str:
    team = competitor.get("team") or {}
    return _fotmob_team_name({"name": team.get("displayName") or team.get("name"),
                              "longName": team.get("name"), "shortName": team.get("shortDisplayName")}, names)


def _espn_goal_items(plays: list, home_id: str, away_id: str) -> list[dict]:
    plays = [play for play in plays if isinstance(play, dict)]
    flagged = any("scoringPlay" in play for play in plays)
    items = []
    for play in plays:
        if play.get("shootout"):
            continue
        kind = str((play.get("type") or {}).get("text", "")).lower()
        if flagged:
            is_goal = bool(play.get("scoringPlay"))
        else:
            is_goal = (kind.startswith("goal") or kind in ("own goal", "penalty - scored")) and "disallow" not in kind
        if not is_goal:
            continue
        clock = play.get("clock")
        raw = clock.get("displayValue") if isinstance(clock, dict) else clock
        if raw in (None, ""):
            raise ValueError("ESPN goal without a clock time")
        team_id = str((play.get("team") or {}).get("id", ""))
        items.append({"minute": _minute_from_text(raw),
                      "side": "h" if team_id == home_id else "a" if team_id == away_id else None,
                      "own": bool(play.get("ownGoal")) or "own goal" in kind})
    return items


def _goals_espn(fixture, home, away, expected, names, ctx):
    kickoff = _fotmob_utc(fixture["kickoff_time"])
    found = {}
    for shift in (-1, 0, 1):
        for event in _espn_events_for_day((kickoff + dt.timedelta(days=shift)).date(), ctx):
            try:
                competition, home_c, away_c = _espn_sides(event)
                if (_espn_team(home_c, names), _espn_team(away_c, names)) != (home, away):
                    continue
                if (int(home_c["score"]), int(away_c["score"])) != expected:
                    continue
                status = ((event.get("status") or competition.get("status") or {}).get("type")) or {}
                if not (status.get("completed") or status.get("state") == "post"):
                    continue
                if abs((_fotmob_utc(event["date"]) - kickoff).total_seconds()) > 18 * 3600:
                    continue
                found[str(event["id"])] = (competition, home_c, away_c)
            except (ValueError, TypeError, KeyError):
                continue
    if len(found) != 1:
        raise ValueError(f"ESPN lookup matched {len(found)} events for {home} vs {away}")
    event_id, (competition, home_c, away_c) = next(iter(found.items()))
    home_id, away_id = str(home_c["team"]["id"]), str(away_c["team"]["id"])
    items = _espn_goal_items(competition.get("details") or [], home_id, away_id)
    if len(items) != sum(expected):  # scoreboard details missing/incomplete: use the match summary
        summary = _espn_get("/summary", {"event": event_id})
        items = _espn_goal_items(summary.get("keyEvents") or [], home_id, away_id)
    return _resolve_goal_sides(items, expected)


# ------------------------------------------------------------------ 2 · Understat
def _understat_name(title: str, names: dict[str, str]) -> str:
    official = set(names.values())
    alias = ALIASES.get(title)
    return alias if alias in official else _fotmob_team_name(title, names)


def _goals_understat(fixture, home, away, expected, names, ctx):
    kickoff = _fotmob_utc(fixture["kickoff_time"])
    season = kickoff.year if kickoff.month >= 7 else kickoff.year - 1
    xhr = {"X-Requested-With": "XMLHttpRequest"}
    key = f"understat:league:{season}"
    if key not in ctx:
        ctx[key] = get_json(f"https://understat.com/getLeagueData/EPL/{season}", xhr, retries=2)
    found = {}
    for match in ctx[key].get("dates") or []:
        try:
            if not match.get("isResult"):
                continue
            if (_understat_name(match["h"]["title"], names), _understat_name(match["a"]["title"], names)) != (home, away):
                continue
            if (int(match["goals"]["h"]), int(match["goals"]["a"])) != expected:
                continue
            found[str(match["id"])] = match
        except (ValueError, TypeError, KeyError):
            continue
    if len(found) != 1:
        raise ValueError(f"Understat lookup matched {len(found)} entries for {home} vs {away}")
    data = get_json(f"https://understat.com/getMatchData/{next(iter(found))}", xhr, retries=2)
    shots = data.get("shots") or {}
    items = []
    for side in ("h", "a"):
        for shot in shots.get(side) or []:
            result = str(shot.get("result", ""))
            if result == "Goal":
                items.append({"minute": _minute_from_text(shot["minute"]), "side": side, "own": False})
            elif result == "OwnGoal":
                items.append({"minute": _minute_from_text(shot["minute"]),
                              "side": "a" if side == "h" else "h", "own": True})
    return _resolve_goal_sides(items, expected)


# ------------------------------------------------------------------ 3 · FotMob
def _goals_fotmob(fixture, home, away, expected, names, ctx):
    match_id = _fotmob_find_match(fixture, home, away, expected, names, ctx)
    details = _fotmob_fetch("/matchDetails", {"matchId": str(match_id)})
    general = details.get("general", {})
    header = details.get("header", {})
    if str(general.get("matchId")) != str(match_id) or int(general.get("leagueId", 0)) != FOTMOB_LEAGUE_ID:
        raise ValueError("FotMob match identity/league mismatch")
    if not general.get("finished") or not header.get("status", {}).get("finished"):
        raise ValueError("FotMob match is not confirmed finished")
    if (_fotmob_team_name(general.get("homeTeam", {}), names),
            _fotmob_team_name(general.get("awayTeam", {}), names)) != (home, away):
        raise ValueError("FotMob teams differ from FPL fixture")
    if abs((_fotmob_utc(general["matchTimeUTCDate"]) - _fotmob_utc(fixture["kickoff_time"])).total_seconds()) > 18 * 3600:
        raise ValueError("FotMob kickoff timestamp mismatch")
    header_teams = header.get("teams", [])
    if len(header_teams) != 2 or tuple(int(x["score"]) for x in header_teams) != expected:
        raise ValueError("FotMob final score differs from FPL")
    return _fotmob_parse_verified_goals(details, expected)


# ------------------------------------------------------------------ 4 · FBref (best effort; often Cloudflare-blocked)
def _fbref_get(url: str, ctx: dict) -> str:
    wait = 6.5 - (time.time() - ctx.get("fbref_last", 0.0))  # FBref's published rate limit is strict
    if wait > 0:
        time.sleep(wait)
    response = requests.get(url, headers=HEADERS,
                            timeout=30)
    ctx["fbref_last"] = time.time()
    if response.status_code != 200:
        raise RuntimeError(f"FBref HTTP {response.status_code} (often blocked by Cloudflare)")
    return response.text


def _fbref_report_link(schedule_html: str, home, away, expected, names) -> str:
    found = set()
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", schedule_html, flags=re.S):
        cells = {m.group(1): m.group(2) for m in
                 re.finditer(r'<t[dh][^>]*data-stat="([a-z_]+)"[^>]*>(.*?)</t[dh]>', row, flags=re.S)}
        if "home_team" not in cells or "away_team" not in cells or "score" not in cells:
            continue
        plain = lambda cell: html_lib.unescape(re.sub(r"<[^>]+>", "", cell)).strip()
        score = re.search(r"(\d+)\s*[–-]\s*(\d+)", plain(cells["score"]))
        link = re.search(r'href="(/en/matches/[^"]+)"', cells.get("match_report", "") + cells["score"])
        if not score or not link:
            continue
        try:
            if (_fotmob_team_name(plain(cells["home_team"]), names),
                    _fotmob_team_name(plain(cells["away_team"]), names)) != (home, away):
                continue
        except ValueError:
            continue
        if (int(score.group(1)), int(score.group(2))) == expected:
            found.add(link.group(1))
    if len(found) != 1:
        raise ValueError(f"FBref schedule matched {len(found)} reports for {home} vs {away}")
    return "https://fbref.com" + next(iter(found))


def _fbref_goal_items(report_html: str) -> list[dict]:
    parts = re.split(r'<div class="event (a|b)">', report_html)
    items = []
    for index in range(1, len(parts) - 1, 2):
        side, chunk = parts[index], parts[index + 1][:700]
        icon = re.search(r'event_icon\s+(goal|own_goal|penalty_goal)(?![\w-])', chunk)
        if not icon:
            continue
        text = html_lib.unescape(re.sub(r"<[^>]+>", " ", chunk))
        minute = re.search(r"(\d+(?:\s*\+\s*\d+)?)\s*['’′]", text)
        if not minute:
            raise ValueError("FBref goal without a minute")
        items.append({"minute": _minute_from_text(minute.group(1)), "side": "h" if side == "a" else "a",
                      "own": icon.group(1) == "own_goal"})
    return items


def _goals_fbref(fixture, home, away, expected, names, ctx):
    if "fbref:schedule" not in ctx:
        ctx["fbref:schedule"] = _fbref_get(
            "https://fbref.com/en/comps/9/schedule/Premier-League-Scores-and-Fixtures", ctx)
    url = _fbref_report_link(ctx["fbref:schedule"], home, away, expected, names)
    return _resolve_goal_sides(_fbref_goal_items(_fbref_get(url, ctx)), expected)


_GOAL_PROVIDERS = {"ESPN": _goals_espn, "Understat": _goals_understat, "FBref": _goals_fbref}


def _verified_fotmob_fixture(fixture: dict, home: str, away: str, expected: tuple[int, int],
                             names: dict[str, str], day_cache: dict,
                             archive: Path) -> dict[str, float]:
    """Name kept for compatibility: tries every goal-minute source in order. Whatever source answers,
    the goals must reproduce the official FPL score before they are used or stored."""
    archive.mkdir(parents=True, exist_ok=True)
    used = day_cache.setdefault("used", set())
    fixture_id = str(fixture["id"])
    cache_path = archive / f"fpl_{fixture_id}.json"
    override_path = archive.parent / "manual_goal_overrides.json"
    if override_path.exists():  # {"<fpl fixture id>": [{"minute": 23, "side": "h"}, ...]}
        try:
            manual = json.loads(override_path.read_text(encoding="utf-8")).get(fixture_id)
        except (OSError, ValueError, AttributeError):
            manual = None
        if manual is not None:
            goals = [{"minute": float(item["minute"]), "side": str(item["side"])} for item in manual]
            minutes = _timeline_from_verified_goals(goals, expected)  # still must equal the FPL score
            used.add("Manual")
            return minutes
    if cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if (cached.get("fixture_id") == fixture_id and cached.get("home") == home and cached.get("away") == away
                    and tuple(cached.get("score", [])) == expected and cached.get("kickoff") == fixture.get("kickoff_time")
                    and cached.get("provider") in ARCHIVED_GOAL_SOURCES and cached.get("schema_version") == 2):
                minutes = _timeline_from_verified_goals(cached["goals"], expected)
                used.add(str(cached["provider"]))
                return minutes
        except (ValueError, OSError, KeyError, TypeError):
            pass
    down = day_cache.setdefault("down", set())
    hard = day_cache.setdefault("hard_failures", {})
    errors = []
    for name in _goal_source_order():
        if name in down:
            continue
        try:
            goals = _GOAL_PROVIDERS[name](fixture, home, away, expected, names, day_cache)
            minutes = _timeline_from_verified_goals(goals, expected)
        except (requests.RequestException, RuntimeError) as error:  # source unreachable / blocked / needs a key
            hard[name] = hard.get(name, 0) + 1
            if hard[name] >= 3:
                down.add(name)
                print(f"GAME STATE: {name} unavailable ({error}); skipping it for the rest of this run.")
            errors.append(f"{name}: {error}")
            continue
        except (ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
            errors.append(f"{name}: {error}")
            continue
        hard[name] = 0
        stored = {"schema_version": 2, "time_basis": "regulation_90", "provider": name,
                  "fixture_id": fixture_id, "kickoff": fixture.get("kickoff_time"),
                  "home": home, "away": away, "score": list(expected), "goals": goals}
        temp = cache_path.with_suffix(".tmp")
        temp.write_text(json.dumps(stored, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(cache_path)
        used.add(name)
        return minutes
    raise ValueError("no source could verify this match -> " + " | ".join(errors)[:400])


def load_game_state_data(boot, gw, cache_dir, fixtures=None):
    """Live FPL fixtures + goal minutes from ESPN, then verified Understat/FBref fallbacks.
    Every match is verified against the official FPL score and stored permanently."""
    requested = _finished_fpl_fixtures(boot, gw, fixtures)
    names = _fotmob_name_map(boot)
    team_names = teams_table(boot).set_index("id")["name"].to_dict()
    archive = Path(cache_dir) / "verified_fotmob_events"
    day_cache: dict = {}
    totals = {n: {"winning": 0.0, "drawing": 0.0, "losing": 0.0, "matches": 0} for n in team_names.values()}
    newly_fetched = 0
    failures = []
    for fixture in sorted(requested, key=lambda item: item["kickoff_time"]):
        home, away = team_names[fixture["team_h"]], team_names[fixture["team_a"]]
        expected = (int(fixture["team_h_score"]), int(fixture["team_a_score"]))
        was_cached = (archive / f"fpl_{fixture['id']}.json").exists()
        try:
            minutes = _verified_fotmob_fixture(fixture, home, away, expected, names, day_cache, archive)
        except (ValueError, KeyError, TypeError, RuntimeError, requests.RequestException) as error:
            failures.append(f"fixture {fixture['id']} ({home} {expected[0]}-{expected[1]} {away}): {error}")
            continue
        if not was_cached:
            newly_fetched += 1
            time.sleep(0.5)
        totals[home]["winning"] += minutes["winning"]
        totals[home]["drawing"] += minutes["drawing"]
        totals[home]["losing"] += minutes["losing"]
        totals[away]["winning"] += minutes["losing"]
        totals[away]["drawing"] += minutes["drawing"]
        totals[away]["losing"] += minutes["winning"]
        totals[home]["matches"] += 1
        totals[away]["matches"] += 1
    if failures:
        shown = "; ".join(failures[:5]) + (f"; ... and {len(failures) - 5} more" if len(failures) > 5 else "")
        raise ValueError(
            f"{len(failures)} fixture(s) could not be verified: {shown}. To fix one by hand, add it to "
            f"{Path(cache_dir) / 'manual_goal_overrides.json'} as "
            '{"<fixture id>": [{"minute": 23, "side": "h"}, {"minute": 71, "side": "a"}]} '
            "(h = home goal, a = away goal; the goal counts must equal the FPL score).")
    rows = []
    for team, value in totals.items():
        if value["matches"] == 0:
            raise ValueError(f"{team} has no completed matches in GW1-GW{gw}")
        total_minutes = 90.0 * value["matches"]
        row = {"team": team, "matches": value["matches"]}
        for key in ("winning", "drawing", "losing"):
            row[key] = value[key] / total_minutes * 100.0
        if abs(row["winning"] + row["drawing"] + row["losing"] - 100.0) > 1e-6:
            raise ValueError(f"Game-state shares for {team} do not total 100%")
        rows.append(row)
    output = pd.DataFrame(rows).sort_values(
        ["winning", "drawing", "losing"], ascending=[False, False, True]).reset_index(drop=True)
    output.attrs["verified_fixture_count"] = len(requested)
    output.attrs["matches_by_team"] = {r["team"]: r["matches"] for r in rows}
    output.attrs["providers"] = sorted(day_cache.get("used") or {"unknown"})
    print(f"GAME STATE: {len(requested)} fixtures verified ({newly_fetched} newly fetched, "
          f"{len(requested) - newly_fetched} from permanent cache). Sources used: {', '.join(output.attrs['providers'])}.")
    return output


def game_state_main(argv=None):
    args = parse(argv)
    root_dir = resolve_out_dir(args.out_dir)
    out_dir = root_dir / "GAME_STATE"
    asset_dir = root_dir / "_assets"
    out_dir.mkdir(parents=True, exist_ok=True)
    boot = fpl_bootstrap()
    period = reporting_period(boot, fpl_fixtures())
    gw = period["gameweek"]
    if gw == 0:
        print("No finished gameweek; GAME_STATE not generated.")
        return None
    try:
        df = load_game_state_data(boot, gw, asset_dir / "gamestate_match_cache", period["fixtures"])
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, requests.RequestException) as error:
        print(f"GAME STATE not regenerated: {error}")
        print("Prior images are archives only; no current output is returned. Re-run once official FPL and verified match data are available.")
        (out_dir / "status.json").write_text(json.dumps({"current": False,
            "requested_range": period["range"], "error": str(error)}, indent=2), encoding="utf-8")
        return None
    team_info = teams_table(boot)
    short = dict(zip(team_info["name"], team_info["short_name"]))
    logos = {} if args.no_logos else load_logos(boot, asset_dir / "badges")
    load_fonts(asset_dir / "fonts")
    logo = resolve_logo(args.logo, asset_dir)
    season = period["season"]
    title = "PREMIER LEAGUE GAME STATE"
    subtitle = f"Time losing / drawing / winning | {season} | {period['range']}"
    if period["provisional"]:
        subtitle += " | Provisional FPL scores"
    footer = (f"{args.channel} | FPL API + {' / '.join(df.attrs['providers'])} verified | "
              f"{period['range']} | {dt.date.today():%d.%m.%Y}")
    note = f"All {len(period['fixtures'])} timelines verified. Regulation minutes only (90-minute cap; stoppage excluded)."
    with tempfile.TemporaryDirectory(prefix="gamestate_", dir=str(root_dir)) as temp:
        temp_dir = Path(temp)
        outputs = _output_paths(temp_dir)
        texts = _text_paths(temp_dir)
        draw_game_state_chart(df, title, subtitle, footer, str(outputs["1"]),
                              logos, short, args.channel, logo, note, layout="1")
        _save_text(texts["1"], _game_state_post(
            df, gw, args.channel, "All 20 teams", period["season"], period["provisional"]))
        _save_report_metadata(temp_dir / "1.metadata.json", period, {
            "report": "GAME_STATE", "team_count": len(df),
            "verified_fixture_count": df.attrs["verified_fixture_count"],
            "matches_by_team": df.attrs["matches_by_team"],
            "goal_providers": df.attrs["providers"],
            "time_basis": "regulation_90", "percentages_sum_to_100": True,
        })
        for generated in temp_dir.iterdir():
            generated.replace(out_dir / generated.name)
    for old_name in ("1A.png", "1B.png", "1A.txt", "1B.txt"):
        (out_dir / old_name).unlink(missing_ok=True)
    (out_dir / "status.json").write_text(json.dumps({"current": True, "gameweek": gw, "verified_fixture_count": df.attrs["verified_fixture_count"]}, indent=2), encoding="utf-8")
    print(f"GAME STATE: full 20-team page updated through GW{gw}.")

    return _output_paths(out_dir)
# Portrait reporting layer. No publishing or player image downloads.
from collections import Counter, defaultdict
from statistics import mean
from PIL import ImageDraw, ImageFont
import tempfile
import subprocess
import sys

REPORT_NAMES = ('xG','DEFCON','GAME_STATE','OPPONENT_EXPLOIT','CHIP_STRATEGY')
W, H = 1080, 1920
CREAM, NAVY, GREEN, RED = '#F4EFE4','#0B1B3A','#1E8E4E','#C0392B'
BIGBALLS_API_KEY = _secret('BIGBALLS_API_KEY')
ODDS_API_KEY = _secret('ODDS_API_KEY')
PLAYER_ELO_API_KEY = _secret('PLAYER_ELO_API_KEY')
# Providers with different definitions must never replace FPL-specific fields.
# Optional keys are not sent to unrelated hosts. No EO is inferred from ownership.

def human_caption(body, tags):
    assert len(tags)==3 and len(set(tags))==3
    suffix='\n\n'+' '.join('#'+x for x in tags)
    body=' '.join(str(body).split())
    if x_len(body+suffix)>280:
        budget=280-x_len(suffix)-1
        body=body[:budget].rsplit(' ',1)[0].rstrip(' ,;:.')+'.'
    result=body+suffix
    assert x_len(result)<=280 and len(re.findall(r'(?<!\w)#\w+',result))==3
    return result

def _xg_post_for_section(segment,gw,channel,label,season=None,provisional=False):
    a=segment.nlargest(1,'xg_total').iloc[0]; b=segment.nlargest(1,'diff').iloc[0]; c=segment.nsmallest(1,'diff').iloc[0]
    return human_caption(f"GW{gw} xG check: {a.team} lead with {a.xg_total:.1f} xG. {b.team} are {b['diff']:+.1f} against xG, while {c.team} are {c['diff']:+.1f}. Which attack would you back?"+(' Data still being checked.' if provisional else ''),['FPL','ExpectedGoals','PremierLeague'])
def _defcon_post_for_section(segment,gw,channel,label,season=None,top_players=None,provisional=False):
    a=segment.nlargest(1,'actions').iloc[0]; b=segment.nlargest(1,'actions90').iloc[0]
    return human_caption(f"GW{gw} defensive contribution watch: {a.team} lead with {a.actions:.0f} actions, while {b.team} lead per 90 ({b.actions90:.1f}). Useful context for finding FPL defensive assets."+(' Data still being checked.' if provisional else ''),['FPL','DEFCON','PremierLeague'])
def _game_state_post(df,gw,channel,label,season=None,provisional=False):
    a=df.nlargest(1,'winning').iloc[0]; b=df.nlargest(1,'losing').iloc[0]; c=df.nlargest(1,'drawing').iloc[0]
    return human_caption(f"GW{gw} game state: {a.team} have led for {a.winning:.0f}% of regulation time, {c.team} have been level for {c.drawing:.0f}%, and {b.team} have trailed for {b.losing:.0f}%. Context matters when picking FPL players."+(' Data still being checked.' if provisional else ''),['FPL','PremierLeague','FPLStats'])

# Embedded branding: original files are stored in the notebook, not fetched from Drive or GitHub.
import base64
from functools import lru_cache
SCALE = 4
W, H = 1080, 1920  # logical drawing units; output is 4320 x 7680
OUTPUT_SIZE = (W*SCALE, H*SCALE)
INK_PREMIUM = '#F5F8FC'
MUTED_PREMIUM = '#C5D2E1'
GOLD_PREMIUM = '#FFD766'
PANEL_PREMIUM = '#101D2D'
RULE_PREMIUM = '#38536A'
ACTIVE_THEME = 'blue'


@lru_cache(maxsize=2)
def _template_original(name):
    if name not in ("01_blue_portrait", "02_green_landscape"): raise ValueError(name)
    with Image.open(Path(__file__).with_name(name+".webp")) as src:
        return src.convert("RGB")
@lru_cache(maxsize=2)
def _template_canvas(theme):
    # Original brand marks and footer, cropped from the embedded artwork only.
    # Fit every crop proportionally; never stretch landscape artwork into portrait.
    from PIL import ImageOps
    src=_template_original('02_green_landscape' if theme=='green' else '01_blue_portrait')
    sw,sh=src.size
    back=Image.new('RGB',OUTPUT_SIZE,'white')
    dark=(4,11,16)
    back.paste(dark,(0,0,W*SCALE,224*SCALE))
    if theme=='green':
        left=src.crop((0,0,round(sw*.38),round(sh*.155)))
        right=src.crop((round(sw*.815),0,sw,round(sh*.145)))
    else:
        left=src.crop((0,0,round(sw*.64),round(sh*.105)))
        right=src.crop((round(sw*.715),0,sw,round(sh*.105)))
    def fit(pic,x,y,w,h):
        pic=ImageOps.contain(pic,(w*SCALE,h*SCALE),Image.Resampling.LANCZOS)
        back.paste(pic,(round((x+w/2)*SCALE-pic.width/2),round((y+h/2)*SCALE-pic.height/2)))
    fit(left,12,7,320,130)
    fit(right,860,7,208,130)
    # Match the reference footer on all five reports, without adding another promo line.
    foot_src=_template_original('02_green_landscape'); fw,fh=foot_src.size
    footer=foot_src.crop((0,round(fh*.901),fw,fh))
    back.paste(dark,(0,1808*SCALE,W*SCALE,H*SCALE))
    fit(footer,8,1865,1064,55)
    return back

class _ScaledDraw:
    def __init__(self,im): self.raw=ImageDraw.Draw(im)
    @staticmethod
    def _coords(coords): return tuple(int(round(v*SCALE)) for v in coords)
    @staticmethod
    def _fill(c):
        return {'#EDE8DE':'#FFFFFF','#FAF7EF':'#FFFFFF','#E4DED1':'#FFFFFF','#D9D2C3':'#E1E6EB','#122235':'#FFFFFF','#0C1929':'#FFFFFF','#263A50':'#E1E6EB'}.get(c,c) if isinstance(c,str) else c
    def rectangle(self,coords,fill=None,outline=None,width=1): return self.raw.rectangle(self._coords(coords),fill=self._fill(fill),outline=outline,width=max(1,int(width*SCALE)))
    def rounded_rectangle(self,coords,radius=0,fill=None,outline=None,width=1): return self.raw.rounded_rectangle(self._coords(coords),radius=int(radius*SCALE),fill=self._fill(fill),outline=outline,width=max(1,int(width*SCALE)))
    def line(self,coords,fill=None,width=1): return self.raw.line(self._coords(coords),fill=fill,width=max(1,int(width*SCALE)))

@lru_cache(maxsize=512)
def _font_cached(size,bold,path):
    for candidate in (path,'DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf'):
        if not candidate: continue
        try: return ImageFont.truetype(candidate,size*SCALE)
        except OSError: pass
    return ImageFont.load_default(size=size*SCALE)

def _font(size,bold=False):
    key='bold' if bold else 'reg'; f=FONTS.get(key)
    path=str(f.get_file() if hasattr(f,'get_file') else f) if f else ''
    return _font_cached(int(size),bool(bold),path)

def _txt(d,s,x,y,w,size=26,color=NAVY,bold=False,align='left',minimum=15,font_role=None):
    def choose_font(fs):
        f=FONTS.get(font_role) if font_role else None
        path=str(f.get_file() if hasattr(f,'get_file') else f) if f else ''
        return _font_cached(int(fs),bool(bold),path) if path else _font(fs,bold)
    s=str(s); raw=d.raw; face=choose_font(size)
    while raw.textlength(s,font=face)>w*SCALE and size>minimum:
        size-=1; face=choose_font(size)
    if raw.textlength(s,font=face)>w*SCALE:
        raise ValueError('Portrait text exceeds available width: '+s)
    if 224 <= y < 1808:
        color={INK_PREMIUM:NAVY,MUTED_PREMIUM:'#42536A',GOLD_PREMIUM:NAVY,'#72E0A5':'#17633E','#7CE9A8':'#17633E','#8EDBFF':'#24538A','#FF9AA6':'#A62C40'}.get(color,color)
    length=raw.textlength(s,font=face)/SCALE
    xx=x+(w-length)/2 if align=='center' else x+w-length if align=='right' else x
    raw.text((round(xx*SCALE),round(y*SCALE)),s,font=face,fill=color,anchor='lt')

def _paste(im,img,x,y,w,h):
    if img is None:return
    try:
        pic=Image.open(img).copy() if isinstance(img,(str,Path)) else img.copy() if isinstance(img,Image.Image) else Image.fromarray(np.asarray(img))
        pic=pic.convert('RGBA'); pic.thumbnail((int(w*SCALE),int(h*SCALE)),Image.Resampling.LANCZOS)
        im.paste(pic,(round((x+w/2)*SCALE-pic.width/2),round((y+h/2)*SCALE-pic.height/2)),pic)
    except (ValueError,TypeError,OSError): pass

def resolve_logo(arg,cache_dir):
    # The approved logo and PL marks are already part of the embedded templates.
    return None

def _portrait(title,subtitle,brand_logo=None):
    theme='green'  # approved common page template for every report
    im=_template_canvas(theme).copy(); d=_ScaledDraw(im)
    words=title.upper().split()
    if len(words)>2:
        # Balance two lines within the center title cell rather than squeezing all text.
        def width(words): return d.raw.textlength(' '.join(words),font=_font(50,True))
        split=min(range(1,len(words)),key=lambda i:max(width(words[:i]),width(words[i:])))
        lines=[' '.join(words[:split]),' '.join(words[split:])]
    else: lines=[' '.join(words)]
    for i,line in enumerate(lines):
        _txt(d,line,337,18+i*57 if len(lines)==2 else 46,518,50,INK_PREMIUM,True,'center',minimum=24,font_role='title')
    _txt(d,subtitle,22,151,1036,28,INK_PREMIUM,True,'center',minimum=15)
    _txt(d,f"{_BOARD_LABEL}  •  FPL VORTEX  •  PREMIER LEAGUE ANALYTICS",25,190,1030,21,GOLD_PREMIUM,True,'center',minimum=14)
    d.line((20,222,1060,222),fill='#4AC28B' if theme=='green' else '#63B7F6',width=2)
    return im,d

def _footer(d,lines):
    d.line((20,1810,1060,1810),fill=GOLD_PREMIUM,width=2)
    for i,line in enumerate([line for line in lines if line][:3]):
        _txt(d,line,22,1817+i*16,1036,15,MUTED_PREMIUM,False,'center',minimum=11)
    # The original branded footer artwork is already on the canvas.

def _portrait_save(im,out,rows):
    out=Path(out); out.parent.mkdir(parents=True,exist_ok=True)
    tags=PngInfo(); tags.add_text('vortex_graphic_number',_BOARD_LABEL)
    tmp=out.with_suffix('.pending.png'); im.save(tmp,'PNG',compress_level=6,pnginfo=tags)
    with Image.open(tmp) as check: assert check.size==OUTPUT_SIZE
    tmp.replace(out)
    out.with_suffix('.layout.json').write_text(json.dumps({'width':OUTPUT_SIZE[0],'height':OUTPUT_SIZE[1],'rows':rows,'renderer':'native 8K template/Pillow','player_photos':False, **({'data':rows['data']} if isinstance(rows,dict) and 'data' in rows else {})},indent=2))
    out.with_suffix('.html').unlink(missing_ok=True)

def _label(p):
    price=p.get('price'); price=f'£{float(price)/10:.1f}m' if price is not None and np.isfinite(float(price)) else 'price N/A'
    return f"{p['name']} ({price}, {eo_label(p.get('id'))})"

def _insight(d,x,y,w,label,value,accent):
    d.rounded_rectangle((x,y,x+w,y+87),radius=8,fill='white',outline='#CBD5E1',width=1)
    _txt(d,label,x+8,y+10,w-16,19,NAVY,True,'center')
    _txt(d,value,x+8,y+39,w-16,27,NAVY,True,'center',minimum=17)

def _club_crest(im,d,logos,team,x,y,w,h):
    """Explicit logo cell, no silent missing crest or fake replacement."""
    image=logos.get(team)
    if image is None:
        _txt(d,'N/A',x,y+max(0,(h-13)/2),w,13,'#68788B',False,'center',minimum=10)
        return False
    _paste(im,image,x,y,w,h)
    return True


# Shared semantic palette. Difficulty bands apply only to actual matchup ratings.
DIFFICULTY_PALETTE = {'easy':('#73D88E','#000000'), 'medium':('#65DAEA','#000000'), 'hard':('#D1D5DB','#000000'), 'hardest':('#B91C35','#FFFFFF')}
def _difficulty_style(rating):
    return DIFFICULTY_PALETTE['easy' if rating>=75 else 'medium' if rating>=50 else 'hard' if rating>=25 else 'hardest']
def _delta_style(value):
    return DIFFICULTY_PALETTE['easy' if value>0 else 'hardest' if value<0 else 'hard']
def _chip_style(value, values):
    # Relative opportunity within this chip, NOT fixture difficulty.
    if value is None: return ('#FFFFFF','#42536A')
    if value<0: return DIFFICULTY_PALETTE['hardest']
    if value==0: return DIFFICULTY_PALETTE['hard']
    positive=[v for v in values if v is not None and v>0]
    if value==max(positive,default=value): return DIFFICULTY_PALETTE['easy']
    return DIFFICULTY_PALETTE['medium' if value>=median(positive) else 'hard']
def _header_cell(d,label,x,y,w,size=20):
    face=_font(size,True)
    while d.raw.textlength(str(label),font=face)>(w-8)*SCALE and size>10:
        size-=1; face=_font(size,True)
    if d.raw.textlength(str(label),font=face)>(w-8)*SCALE: raise ValueError('Header does not fit: '+str(label))
    length=d.raw.textlength(str(label),font=face)/SCALE
    d.raw.text((round((x+(w-length)/2)*SCALE),round(y*SCALE)),str(label),font=face,fill='white',anchor='lt')


def _draw_ranked_chart(shares,cats,title,subtitle,footer,out,logos=None,short=None,channel=CHANNEL,brand_logo=None,note=None,top_players=None,photos=None,mode='xg',layout='1',rank_offset=0):
    im,d=_portrait(title,subtitle,brand_logo); logos=logos or {}; short=short or {}; top_players=top_players or {}
    if not 1<=len(shares)<=20: raise ValueError('Expected up to 20 clubs')
    rule='#C6CFDB'; thin='#E1E6EC'; mute='#42536A'
    # Compact rank/club, standalone team metrics, a dedicated positional bar,
    # and three player rows with individually aligned values.
    team_cols=[('RANK / CLUB',20,110)]
    metrics=[('xG',130,60),('G',190,48),('G−xG',238,71)] if mode=='xg' else [('ACTIONS',130,101),('/90',231,78)]
    player_cols=[('PLAYER',617,179),('PRICE',796,71),('EO%',867,69),('xG' if mode=='xg' else 'DC',936,58),('SHARE',994,66)]
    d.rounded_rectangle((20,227,1060,257),radius=5,fill=NAVY)
    for lab,x,w in team_cols+metrics+[('POSITIONAL SHARE',309,308)]+player_cols:
        _header_cell(d,lab,x,230,w,22)
    audit=[]; shortcat={'forwards':'FWD','midfielders':'MID','defenders':'DEF','goalkeepers':'GK','regular_play':'OPEN','free_kicks':'FK','penalties':'PEN','corners':'COR','throw_ins':'THR','fast_breaks':'FAST','other':'OTH'}
    start=258; rh=73; end=start+rh*len(shares)
    for i,(_,r) in enumerate(shares.iterrows()):
        y=start+i*rh; team=str(r.team); d.rounded_rectangle((20,y+1,1060,y+rh-1),radius=4,fill='white',outline=rule,width=1)
        crest=_club_crest(im,d,logos,team,48,y+7,56,37)
        _txt(d,f'{i+1+rank_offset}. {short.get(team,team)}',22,y+45,106,24,NAVY,True,'center',minimum=12)
        if mode=='xg':
            values=[(f'{r.xg_total:.1f}',130,60,NAVY),(f'{r.goals:.0f}',190,48,NAVY),(f'{r["diff"]:+.1f}',238,71,'#17633E' if r['diff']>=0 else '#A62C40')]
        else: values=[(f'{r.actions:,.0f}',130,101,NAVY),(f'{r.actions90:.1f}',231,78,NAVY)]
        for j,(v,x,w,c) in enumerate(values):
            bg,fg=_delta_style(float(r['diff'])) if mode=='xg' and j==2 else ('#F0F2F5','#000000')
            d.rounded_rectangle((x+3,y+15,x+w-3,y+58),radius=4,fill=bg)
            _txt(d,v,x+5,y+24,w-10,26,fg,True,'center',minimum=12)
        # Position names and percentages ABOVE the stacked bar, even for tiny/zero segments.
        x0=315; bw=296; cursor=x0; cw=bw/len(cats)
        for j,(k,lab,c) in enumerate(cats):
            v=float(r[k]); assert np.isfinite(v) and -0.01<=v<=100.01
            x=x0+j*cw
            _txt(d,shortcat.get(k,lab),x+1,y+4,cw-2,19,NAVY,True,'center',minimum=10)
            _txt(d,f'{v:.0f}%',x+1,y+24,cw-2,23,NAVY,True,'center',minimum=12)
        d.rectangle((x0,y+45,x0+bw,y+66),fill='#E1E6EB')
        for k,lab,c in cats:
            seg=bw*max(0,float(r[k]))/100
            if seg>0 and cursor<x0+bw: d.rectangle((cursor,y+45,min(cursor+seg,x0+bw),y+66),fill=c)
            cursor+=seg
        picks=top_players.get(team,[])[:3]; pa=[]
        for j in range(3):
            py=y+3+j*23
            if j: d.line((617,py-2,1060,py-2),fill=thin)
            if j>=len(picks):
                _txt(d,'No verified player',620,py,173,17,mute,False,minimum=10); continue
            p=picks[j]; price=p.get('price'); money=f'£{float(price)/10:.1f}m' if price is not None and np.isfinite(float(price)) else 'N/A'
            val=float(p['value']); total=float(r.xg_total if mode=='xg' else r.actions); share=100*val/total if total>0 else 0
            eo=eo_label(p.get('id')); eo_value=eo.removesuffix(' EO') if eo!='EO N/A' else 'N/A'
            # The upstream player list uses official FPL web_name; preserve it verbatim.
            fields=[(str(p['name']),617,179,21,'left'),(money,796,71,19,'center'),(eo_value,867,69,19,'center'),(f'{val:.1f}' if mode=='xg' else f'{val:.0f}',936,58,21,'center'),(f'{share:.1f}%',994,66,19,'center')]
            for idx,(v,x,w,fs,align) in enumerate(fields): _txt(d,v,x+3,py,w-6,fs,NAVY,idx in (0,3),align,minimum=8 if idx==0 else 10)
            pa.append({'id':p.get('id'),'name':p['name'],'price':price,'eo':eo,'value':val,'share':share})
        audit.append({'team':team,'crest_present':crest,'metrics':{k:float(r[k]) for k in (['xg_total','goals','diff'] if mode=='xg' else ['actions','actions90'])},'position_percent':{k:float(r[k]) for k,lab,c in cats},'players':pa})
    for x in [130]+([190,238] if mode=='xg' else [231])+[309,617,796,867,936,994,1060]:
        d.line((x,start,x,end),fill=rule if x in (130,309,617,1060) else thin,width=1)
    d.line((20,end,1060,end),fill=rule,width=1)
    for j,(k,lab,c) in enumerate(cats):
        cw=1020/len(cats); x=30+j*cw; d.rectangle((x,1727,x+18,1745),fill=c); _txt(d,lab,x+24,1726,cw-28,17,NAVY,True,minimum=11)
    if mode=='xg':
        a=shares.nlargest(1,'xg_total').iloc[0]; b=shares.nlargest(1,'diff').iloc[0]; c=shares.nsmallest(1,'diff').iloc[0]
        summary=f'Highest xG: {a.team} {a.xg_total:.1f} | Above: {b.team} {b["diff"]:+.1f} | Below: {c.team} {c["diff"]:+.1f}'
    else:
        a=shares.nlargest(1,'actions').iloc[0]; b=shares.nlargest(1,'actions90').iloc[0]; summary=f'Most actions: {a.team} {a.actions:,.0f} | Best /90: {b.team} {b.actions90:.1f}'
    _txt(d,summary,28,1752,1024,20,NAVY,True,'center',minimum=13)
    _txt(d,eo_scope(),28,1781,1024,17,mute,False,'center',minimum=12)
    _footer(d,[footer,note or '']); _portrait_save(im,out,{'data':audit,'club_crests':sum(r['crest_present'] for r in audit),'player_columns':['name','price','EO%','xG' if mode=='xg' else 'DC','share%']})

def draw_game_state_chart(df,title,subtitle,footer,out,logos=None,short=None,channel=CHANNEL,brand_logo=None,note=None,layout='1'):
    im,d=_portrait(title,subtitle,brand_logo); logos=logos or {}; short=short or {}
    cols=[('losing','TRAILING','#B91C35'),('drawing','LEVEL','#65DAEA'),('winning','LEADING','#73D88E')]
    d.rounded_rectangle((26,227,1054,264),radius=5,fill=NAVY)
    _header_cell(d,'RANK / CLUB',26,235,191,21)
    for j,(k,label,c) in enumerate(cols): _header_cell(d,label,225+j*275,235,262,23)
    for i,(_,r) in enumerate(df.iterrows()):
        y=269+i*65; team=str(r.team); d.rounded_rectangle((26,y,1054,y+62),radius=7,fill='#122235' if i%2==0 else '#0C1929',outline='#D0D8E2',width=1)
        _txt(d,i+1,34,y+22,28,19,GOLD_PREMIUM,True,'center'); _club_crest(im,d,logos,team,62,y+5,55,52); _txt(d,short.get(team,team),120,y+18,93,26,INK_PREMIUM,True,'center',minimum=16)
        for j,(k,label,c) in enumerate(cols):
            v=float(r[k]); assert np.isfinite(v) and 0<=v<=100
            x=225+j*275; d.rounded_rectangle((x,y+35,x+252,y+53),radius=5,fill='#263A50')
            if v>0: d.rounded_rectangle((x,y+35,x+252*v/100,y+53),radius=3,fill=c)
            bg,fg=DIFFICULTY_PALETTE[{'losing':'hardest','drawing':'medium','winning':'easy'}[k]]
            d.rounded_rectangle((x+63,y+2,x+189,y+33),radius=4,fill=bg)
            _txt(d,f'{v:.1f}%',x+63,y+5,126,26,fg,True,'center')
    for x in (217,497,772): d.line((x,269,x,269+65*len(df)),fill='#CBD5E1',width=1)
    for i,(k,label,c) in enumerate(cols):
        a=df.nlargest(1,k).iloc[0]; _insight(d,30+i*340,1610,330,'MOST '+label,f'{a.team} · {a[k]:.1f}%',c)
    _txt(d,'Share of verified regulation match time',30,1733,1020,23,MUTED_PREMIUM,True,'center')
    _footer(d,[footer,note or '']); _portrait_save(im,out,len(df))


# Embedded independent analytics (no checkout, no credentials for GitHub).
from dataclasses import dataclass
from itertools import product
from collections import Counter, defaultdict
from statistics import mean, median
from math import isfinite
from types import SimpleNamespace
from zoneinfo import ZoneInfo
from csv import DictReader
from urllib.parse import quote
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

ET = ZoneInfo('America/New_York')
API = 'https://fantasy.premierleague.com/api'
EO = None
_RUN_BOOT = None
_RUN_FIXTURES = None

def _atomic_json(path, payload):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix('.tmp'); tmp.write_text(json.dumps(payload),encoding='utf-8'); tmp.replace(path)

def sample_eo(boot, root):
    """MY-FPL-DATA observed EO method: public multipliers, current top-50 sample.
    Never use overall selection as EO; only a same-season, same-GW cache is eligible.
    """
    now=dt.datetime.now(dt.timezone.utc)
    locked=[e['id'] for e in boot['events'] if e.get('deadline_time') and dt.datetime.fromisoformat(e['deadline_time'].replace('Z','+00:00'))<=now]
    if not locked: return None
    gw=max(locked); season=season_start_year(boot)
    path=Path(root)/'_assets'/'eo_latest.json'
    def cached(max_hours):
        try:
            data=json.loads(path.read_text()); age=(now-dt.datetime.fromisoformat(data['observed_at'])).total_seconds()/3600
            if data['season']==season and data['gameweek']==gw and 0<=age<=max_hours and data['sample_size']>=20 and data['source']==API+'/leagues-classic/314/standings/': return data
        except (OSError,ValueError,KeyError,TypeError): pass
    hit=cached(2)
    if hit: return hit
    source=API+'/leagues-classic/314/standings/'
    try:
        data=get_json(source,retries=2)
        if data['league']['name'].casefold()!='overall': raise ValueError('Not Overall league')
        leaders=data['standings']['results'][:50]
        if len(leaders)<20 or len({r['entry'] for r in leaders})!=len(leaders): raise ValueError('Incomplete standings')
        def fetch(row):
            try:
                p=get_json(f"{API}/entry/{row['entry']}/event/{gw}/picks/",retries=2)['picks']
                if len(p)!=15 or len({r['element'] for r in p})!=15 or any(type(r['multiplier']) is not int or not 0<=r['multiplier']<=3 for r in p) or not 11<=sum(r['multiplier'] for r in p)<=18: return None
                return row['rank'],p
            except Exception: return None
        with ThreadPoolExecutor(max_workers=6) as pool: valid=[v for v in pool.map(fetch,leaders) if v is not None]
        if len(valid)<20: raise ValueError('Too few valid manager picks')
        weighted=Counter()
        for rank,picks in valid:
            for p in picks: weighted[str(p['element'])]+=p['multiplier']
        result={'season':season,'gameweek':gw,'observed_at':dt.datetime.now(dt.timezone.utc).isoformat(),'source':source,'sample_size':len(valid),'requested':len(leaders),'rank_range':[min(r for r,_ in valid),max(r for r,_ in valid)],'percent':{k:round(v*100/len(valid),1) for k,v in weighted.items()},'exact_global':False}
        _atomic_json(path,result); return result
    except Exception as e:
        print('EO unavailable live:',type(e).__name__,'; trying labelled same-GW cache')
        return cached(24)

def eo_label(pid):
    return f"{EO['percent'].get(str(pid),0):.1f}% EO" if EO and pid is not None else 'EO N/A'

def eo_scope():
    return (f"EO: {EO['sample_size']}/{EO['requested']} current top managers · GW{EO['gameweek']} · {EO['observed_at'][:10]} UTC" if EO else 'EO unavailable; no ownership substitution')

@dataclass
class FplSnapshot:
    players:list; teams:dict; events:list; fixtures:list; fetched_at:object
    total_entries:object=None; chips:tuple=(); game_config:object=None
    def gameweek(self):
        future=[(dt.datetime.fromisoformat(e['deadline_time'].replace('Z','+00:00')),e['id']) for e in self.events if e.get('deadline_time') and not e.get('finished')]
        return min((v for v in future if v[0]>self.fetched_at),default=(None,0))[1]
    def name(self,p): return str(p.get('web_name') or p.get('second_name') or 'Unknown')
    def photo_code(self,p): return p.get('code')

def latest_completed_gw(s):
    return max((e['id'] for e in s.events if e.get('finished') is True and all(f.get('finished') is True for f in s.fixtures if f.get('event')==e['id'])),default=None)

def season_id(s,now):
    start=next((dt.datetime.fromisoformat(e['deadline_time'].replace('Z','+00:00')) for e in s.events if e['id']==1),now)
    y=start.year if start.month>=7 else start.year-1
    return f'{y}-{(y+1)%100:02d}'

# Original Telegram shot-based method, independent PUBLIC FPL-Core-Insights data.
# Downloaded inputs are cached in your Drive; no user-owned repository is read.
ARCHIVE='https://raw.githubusercontent.com/olbauday/FPL-Core-Insights/main/data'
POSITIONS={2:'DEF',3:'MID',4:'FWD'}
CORE_POSITIONS={'DEFENDER':2,'MIDFIELDER':3,'FORWARD':4,**{v:k for k,v in POSITIONS.items()}}
PRIOR_MATCHES=4
MIN_MINUTES=350
MIN_LINKED_XG=.80

def archive_url(year,name,gw=None):
    path=f'By Tournament/Premier League/GW{gw}/{name}' if gw else name
    return f'{ARCHIVE}/{year}-{year+1}/{quote(path,safe="/")}'

def kickoff(value):
    t=dt.datetime.fromisoformat(value.replace('Z','+00:00'))
    return t.replace(tzinfo=dt.timezone.utc) if t.tzinfo is None else t

def integral(value):
    v=float(value)
    if not v.is_integer() or v<0: raise ValueError('Invalid integer')
    return int(v)

def positional_history(s,through,year,session):
    rounds=sorted({f['event'] for f in s.fixtures if type(f.get('event')) is int and f['event']<=through and f.get('finished') is True})
    root=resolve_out_dir(None)/'_assets'/'positional_history'/str(year); root.mkdir(parents=True,exist_ok=True)
    identity=archive_url(year,'players.csv'); names=('matches.csv','shots.csv','playermatchstats.csv')
    paths=[identity]+[archive_url(year,n,w) for w in rounds for n in names]
    def load(uri):
        import hashlib
        cache=root/(hashlib.sha256(uri.encode()).hexdigest()+'.csv')
        try:
            for attempt in range(3):
                try:
                    r=requests.get(uri,timeout=(15,40))
                    r.raise_for_status()
                    break
                except requests.RequestException as e:
                    code=e.response.status_code if e.response is not None else None
                    if attempt==2 or (code is not None and code not in (408,429,500,502,503,504)): raise
                    time.sleep(2**attempt)
            body=r.text
            rows=list(DictReader(io.StringIO(body)))
            if not rows: raise ValueError('Empty archive')
            return rows,body,cache
        except (requests.RequestException,ValueError):
            if not cache.exists(): raise
            body=cache.read_text(); return list(DictReader(io.StringIO(body))),None,cache
    with ThreadPoolExecutor(max_workers=6) as pool: loaded=dict(zip(paths,pool.map(load,paths)))
    batches={k:v[0] for k,v in loaded.items()}
    roster={integral(p['player_id']):(integral(p['player_code']),p['position'].strip().upper()) for p in batches[identity] if p.get('player_id') and p.get('player_code')}
    counts,conceded,minutes,npxg=Counter(),defaultdict(float),Counter(),defaultdict(float)
    total_xg=linked_xg=0.
    for week in rounds:
        official={(kickoff(f['kickoff_time']),s.teams[f['team_h']]['code'],s.teams[f['team_a']]['code']):(f['team_h'],f['team_a']) for f in s.fixtures if f.get('event')==week and f.get('finished') is True}
        match_rows,shots,appearances=(batches[archive_url(year,n,week)] for n in names)
        matched={}; used=set()
        for row in match_rows:
            if str(row['finished']).casefold() not in ('true','1'): continue
            key=(kickoff(row['kickoff_time']),integral(row['home_team']),integral(row['away_team']))
            if key in official:
                if key in used or row['match_id'] in matched: raise ValueError('Duplicate archive fixture')
                used.add(key); matched[row['match_id']]=official[key]
        if used!=official.keys() or not matched: raise ValueError(f'Missing archive fixtures GW{week}')
        for h,a in matched.values(): counts[h,'H']+=1; counts[a,'A']+=1
        covered_minutes=set(); covered_shots=set(); appearance_ids=set(); shot_ids=set()
        for row in appearances:
            match=row['match_id']; played=float(row['minutes_played'] or 0)
            if match not in matched or not played: continue
            if not isfinite(played) or not 0<played<=130: raise ValueError('Invalid minutes')
            pid=integral(row['player_id'])
            if (match,pid) in appearance_ids: raise ValueError('Duplicate appearance')
            appearance_ids.add((match,pid)); covered_minutes.add(match)
            if pid in roster: minutes[roster[pid][0]]+=played
        for row in shots:
            match=row['match_id']
            if match not in matched: continue
            key=match,row['shot_index']
            if key in shot_ids or not row['situation'].strip(): raise ValueError('Invalid shot identity')
            shot_ids.add(key); covered_shots.add(match)
            if row['situation'].strip().casefold()=='penalty' or row['outcome'].strip().casefold().replace('_','').replace('-','').replace(' ','')=='owngoal': continue
            value=float(row['xg']); side=str(row['is_home']).casefold()
            if not 0<=value<=1 or side not in ('true','false','1','0'): raise ValueError('Invalid shot')
            total_xg+=value
            if not row['player_id'].strip(): continue
            pid=integral(row['player_id'])
            if pid not in roster or (match,pid) not in appearance_ids: continue
            code,label=roster[pid]
            if label not in CORE_POSITIONS and label not in ('GOALKEEPER','GKP','GK'): continue
            linked_xg+=value; pos=CORE_POSITIONS.get(label); npxg[code]+=value
            if pos:
                h,a=matched[match]; club,venue=(a,'A') if side in ('true','1') else (h,'H'); conceded[club,venue,pos]+=value
        if covered_minutes!=matched.keys() or covered_shots!=matched.keys(): raise ValueError('Incomplete archive coverage')
    if total_xg<=0 or linked_xg/total_xg<MIN_LINKED_XG: raise ValueError('Insufficient linked npxG')
    for rows,body,cache in loaded.values():
        if body is not None:
            tmp=cache.with_suffix('.tmp'); tmp.write_text(body); tmp.replace(cache)
    return counts,conceded,minutes,npxg,paths,linked_xg/total_xg

def matchup_percentiles(counts,conceded,clubs):
    result={}
    for venue in ('H','A'):
        peers=[c for c in clubs if counts[c,venue]>0]; n=sum(counts[c,venue] for c in peers)
        if len(peers)<2: raise ValueError('Insufficient venue history')
        for pos in POSITIONS:
            prior=sum(conceded[c,venue,pos] for c in peers)/n
            rates={c:(conceded[c,venue,pos]+PRIOR_MATCHES*prior)/(counts[c,venue]+PRIOR_MATCHES) for c in peers}
            for c,r in rates.items():
                below=sum(v<r-1e-10 for v in rates.values()); tied=sum(abs(v-r)<=1e-10 for v in rates.values()); result[c,venue,pos]=(below+.5*(tied-1))*100/(len(peers)-1)
    return result

def build_vulnerability(slot,s,now,session,history=None):
    counts,conceded,minutes,npxg,sources,coverage=history
    rating=matchup_percentiles(counts,conceded,s.teams); gw=s.gameweek(); rows=[]
    for p in s.players:
        code,club,pos=p.get('code'),p.get('team'),p.get('element_type')
        if pos not in POSITIONS or minutes[code]<MIN_MINUTES or p.get('status')!='a' or p.get('chance_of_playing_next_round') not in (None,100): continue
        pairs=[(f['team_a'],'A') if club==f['team_h'] else (f['team_h'],'H') for f in s.fixtures if f.get('event')==gw and not f.get('finished') and club in (f['team_h'],f['team_a'])]
        if not pairs or any((opp,v,pos) not in rating for opp,v in pairs): continue
        own=float(p['selected_by_percent'])
        if not 0<=own<=100: raise ValueError('Invalid ownership')
        rows.append({'id':p['id'],'name':s.name(p),'position':POSITIONS[pos],'x':90*npxg[code]/minutes[code],'y':mean(rating[opp,v,pos] for opp,v in pairs),'own':own,'opponent':' / '.join(f"{s.teams[opp]['short_name']} ({'H' if v=='A' else 'A'})" for opp,v in pairs)})
    if len(rows)<6: raise ValueError('Too few verified players')
    return SimpleNamespace(extra={'rows':rows})

# Embedded chip model: reference squad, legal MILP, four independent scenarios.
QUOTAS={1:2,2:5,3:5,4:3}; START_MINIMUM={1:1,2:3,3:2,4:1}; BUDGET=1000
CHIPS={'bboost':'Bench Boost','wildcard':'Wildcard','freehit':'Free Hit','3xc':'Triple Captain'}
RULES_URL='https://www.premierleague.com/en/news/4679879/whats-happening-with-fpl-chips-in-202627'

def number(value,default=0):
    try: v=float(value); return v if isfinite(v) else default
    except (TypeError,ValueError): return default

def solve(candidates,values,*,time_limit=35,first_week_weight=1.2,bench_weight=.08,roster_priority=None):
    points=np.asarray(values,dtype=float).T; weeks,n=points.shape; size=n*(1+2*weeks)
    weights=np.ones(weeks); weights[0]=first_week_weight; week_value=points*weights[:,None]; roster_value=bench_weight*week_value.sum(axis=0)
    if roster_priority is not None: roster_value=np.asarray(roster_priority,dtype=float); week_value=np.zeros_like(points)
    objective=np.concatenate((roster_value,week_value.ravel(),week_value.ravel()))
    ids=[]; rows=[]; data=[]; lower=[]; upper=[]
    def constraint(cols,lo,hi,coeff=None):
        cols=list(cols); ids.extend(cols); rows.extend([len(lower)]*len(cols)); data.extend([1]*len(cols) if coeff is None else coeff); lower.append(lo); upper.append(hi)
    positions={p:[i for i,r in enumerate(candidates) if r['element_type']==p] for p in QUOTAS}
    for p,q in QUOTAS.items(): constraint(positions[p],q,q)
    for club in sorted({p['team'] for p in candidates}): constraint((i for i,p in enumerate(candidates) if p['team']==club),0,3)
    constraint(range(n),0,BUDGET,[p['now_cost'] for p in candidates])
    for w in range(weeks):
        start=n*(w+1); captain=n*(weeks+w+1); constraint(range(start,start+n),11,11); constraint(range(captain,captain+n),1,1)
        for p,q in START_MINIMUM.items(): constraint((start+i for i in positions[p]),q,1 if p==1 else QUOTAS[p])
        for i in range(n): constraint((start+i,i),-np.inf,0,(1,-1)); constraint((captain+i,start+i),-np.inf,0,(1,-1))
    matrix=coo_matrix((np.asarray(data,dtype=float),(rows,ids)),shape=(len(lower),size)).tocsc()
    result=milp(-objective,integrality=np.ones(size),bounds=Bounds(0,1),constraints=LinearConstraint(matrix,lower,upper),options={'time_limit':time_limit,'mip_rel_gap':.003})
    if result.x is None or result.status not in (0,1): raise ValueError('No legal £100m squad found')
    selected=list(np.flatnonzero(result.x[:n]>.5)); starts=[]; captains=[]
    for w in range(weeks):
        xi=list(np.flatnonzero(result.x[n*(w+1):n*(w+2)]>.5)); cap=list(np.flatnonzero(result.x[n*(weeks+w+1):n*(weeks+w+2)]>.5)); counts=Counter(candidates[i]['element_type'] for i in xi)
        if len(xi)!=11 or len(cap)!=1 or cap[0] not in xi or not set(xi)<=set(selected) or counts[1]!=1 or any(counts[p]<q for p,q in START_MINIMUM.items()): raise ValueError('Illegal XI')
        starts.append(xi); captains.append(cap[0])
    squad=[candidates[i] for i in selected]
    if Counter(p['element_type'] for p in squad)!=QUOTAS or max(Counter(p['team'] for p in squad).values())>3 or sum(p['now_cost'] for p in squad)>BUDGET: raise ValueError('Illegal squad')
    return selected,starts,captains

def five_gw_fixtures(s,p):
    result=[]
    for gw in range(s.gameweek(),min(s.gameweek()+5,39)):
        fs=[f for f in s.fixtures if f.get('event')==gw and not f.get('finished') and p['team'] in (f['team_h'],f['team_a'])]
        for f in fs:
            home=p['team']==f['team_h']; opp=f['team_a'] if home else f['team_h']; fdr=f.get('team_h_difficulty' if home else 'team_a_difficulty')
            if type(fdr) is not int or fdr not in range(1,6) or not f.get('id'): raise ValueError('Missing official fixture difficulty/ID')
            result.append({'gw':gw,'opponent':s.teams[opp]['short_name'],'venue':'H' if home else 'A','fdr':fdr,'fixture_id':f['id']})
    return result

def forecast_pool(s,weeks):
    finished=Counter(c for f in s.fixtures if f.get('finished') is True for c in (f['team_h'],f['team_a'])); official_next={e['id'] for e in s.events if e.get('is_next') is True}; players=[]; fixture_lists=[]; values=[]
    for p in s.players:
        team,pos,price=(p.get(k) for k in ('team','element_type','now_cost'))
        if team not in s.teams or pos not in QUOTAS or type(price) is not int or price<=0: continue
        fixtures=five_gw_fixtures(s,p); games=finished[team]; minutes=number(p.get('minutes')); starts=number(p.get('starts'))
        rate=(number(p.get('total_points'))+10)/(games+5); base=max(0,.75*rate+.25*number(p.get('form')))
        if not minutes and not starts: base=0.
        status=p.get('status'); chance=p.get('chance_of_playing_next_round'); availability=min(1,max(0,number(chance)/100)) if chance is not None else float(status=='a'); points=[]
        for week in weeks:
            matches=[f for f in fixtures if f['gw']==week]; avail=availability if week==weeks[0] or status!='a' else 1.
            estimates=[base*(1+.13*(3-f['fdr'])+(.05 if f['venue']=='H' else -.05))*avail for f in matches]; ep=number(p.get('ep_next'),-1)
            if matches and week in official_next and ep>=0 and status in ('a','d'):
                total=sum(estimates); w=.35 if minutes else 1.; blended=(1-w)*total+w*ep; estimates=[blended*(v/total if total else 1/len(matches)) for v in estimates]
            points.append(sum(estimates))
            for f,v in zip(matches,estimates): f['estimated_xpts']=v
        players.append(p); fixture_lists.append(fixtures); values.append(points)
    return players,fixture_lists,values

def lineups(players,points,squad):
    positions={p:sorted((i for i in squad if players[i]['element_type']==p),key=lambda i:(-points[i],players[i]['id'])) for p in QUOTAS}
    formations=(positions[1][:1]+positions[2][:d]+positions[3][:m]+positions[4][:10-d-m] for d,m in product(range(3,6),range(2,6)) if 1<=10-d-m<=3)
    def score(xi): return sum(points[i] for i in xi)+max(points[i] for i in xi)
    xi=max(formations,key=score); cap=max(xi,key=lambda i:(points[i],-players[i]['id'])); return score(xi),cap,sorted(set(squad)-set(xi),key=lambda i:-points[i])

def continuation(players,columns,bypos,squad,first_move=0):
    squad=set(squad); scores=[]
    for off,points in enumerate(columns):
        if off>=first_move:
            remaining=columns[off:]; old=[lineups(players,w,squad)[0] for w in remaining]; best_gain=.05; best=None; clubs=Counter(players[i]['team'] for i in squad); cost=sum(players[i]['now_cost'] for i in squad)
            for out in sorted(squad):
                p=players[out]
                for new in bypos[off][p['element_type']]:
                    if new in squad: continue
                    q=players[new]
                    if cost-p['now_cost']+q['now_cost']>BUDGET or (q['team']!=p['team'] and clubs[q['team']]>=3): continue
                    changed=(squad-{out})|{new}; gain=sum(lineups(players,w,changed)[0]-v for w,v in zip(remaining,old))
                    if gain>best_gain: best_gain,best=gain,changed
            if best is not None: squad=best
        scores.append(lineups(players,points,squad))
    return scores

def chip_windows(chips):
    result={c:[] for c in CHIPS}
    for row in chips:
        if not isinstance(row,dict) or row.get('name') not in result: continue
        a,b=row.get('start_event'),row.get('stop_event')
        if type(a) is int and type(b) is int and 1<=a<=b<=38: result[row['name']].append((a,b))
    for windows in result.values():
        windows.sort()
        if not windows or any(a[1]>=b[0] for a,b in zip(windows,windows[1:])): raise ValueError('Official chip windows unavailable')
    return result

def chip_usage(s,chip,window,before):
    through=min(before-1,latest_completed_gw(s) or 0)
    if type(s.total_entries) is not int or s.total_entries<=0: return None,through
    events={r['id']:r for r in s.events}; total=0
    for gw in range(window[0],min(through,window[1])+1):
        e=events.get(gw,{}); rows=e.get('chip_plays')
        if not e.get('finished') or not isinstance(rows,list) or not rows: return None,through
        counts=[r.get('num_played') for r in rows if r.get('chip_name')==chip]
        if len(counts)>1 or any(type(n) is not int or n<0 for n in counts): return None,through
        total+=sum(counts)
    return (round(100*total/s.total_entries,1) if total<=s.total_entries else None),through

def build_chip_strategy(slot,s,now,session):
    start=s.gameweek()
    if not start: raise ValueError('No upcoming deadline')
    weeks=list(range(start,min(start+5,39))); windows=chip_windows(s.chips); players,fixtures,values=forecast_pool(s,weeks)
    from vortex import my_fpl_data
    from vortex import local_projection
    if local_projection.configured():
        try:
            edition = local_projection.editorial_payload(s, now)
        except local_projection.UnusableLocalProjection:
            edition = None
    else:
        edition = my_fpl_data.load(s, now, weeks)
    master = my_fpl_data.apply_points(edition, players, fixtures, weeks) if edition else None
    if master is not None:
        values = master
    reference,_,_=solve(players,[[0.] for _ in players],time_limit=10,roster_priority=[number(p.get('selected_by_percent')) for p in players])
    active=[i for i,p in enumerate(players) if p.get('status') in ('a','d') and (number(p.get('minutes'))>0 or number(p.get('ep_next'))>0)]; candidates=[players[i] for i in active]
    if len(candidates)<15: raise ValueError('Insufficient active players')
    games=Counter(c for f in s.fixtures if f.get('finished') is True for c in (f['team_h'],f['team_a'])); columns=list(zip(*values,strict=True)); bypos=[{p:sorted((i for i in active if players[i]['element_type']==p),key=lambda i:(-sum(values[i][off:]),players[i]['id']))[:12] for p in QUOTAS} for off in range(len(weeks))]
    baseline=continuation(players,columns,bypos,reference,first_move=0 if start>1 else 1); rows={c:[] for c in CHIPS}
    for off,gw in enumerate(weeks):
        points=columns[off]; score,cap,bench=baseline[off]; secure=sum(points[i]>0 and players[i].get('status')=='a' and number(players[i].get('starts'))>=.65*max(1,games[players[i]['team']]) for i in bench)
        matches=[f"{r['opponent']} ({r['venue']})" for r in fixtures[cap] if r['gw']==gw]; p=players[cap]
        details={'bboost':(sum(points[i] for i in bench),f'{secure}/4 regular bench starters. Confirm all four can play.'),'3xc':(points[cap],f"{s.name(p)} (£{p['now_cost']/10:.1f}m, {eo_label(p['id'])}) vs {' / '.join(matches) or 'blank'}")}
        for chip,end in (('freehit',off+1),('wildcard',len(weeks))):
            if not any(a<=gw<=b for a,b in windows[chip]): continue
            chosen,_,_=solve(candidates,[values[i][off:end] for i in active],time_limit=10,first_week_weight=1.,bench_weight=0.); squad=[active[i] for i in chosen]; path=continuation(players,columns[off:end],bypos[off:end],squad,first_move=1); gain=sum(w[0] for w in path)-sum(baseline[i][0] for i in range(off,end)); details[chip]=(gain,'One-week rebuild; squad reverts.' if chip=='freehit' else f'Permanent rebuild; gain through GW{weeks[-1]}.')
        for c in CHIPS:
            entry=details.get(c); legal=any(a<=gw<=b for a,b in windows[c]); rows[c].append({'gw':gw,'xpts':round(entry[0],2) if legal and entry else None,'detail':entry[1] if legal and entry else 'Ineligible','conditional':c=='bboost' and secure<4,'player_id':p['id'] if c=='3xc' else None})
    current={c:next((w for w in ws if w[1]>=start),None) for c,ws in windows.items()}; available={c:[r for r in rows[c] if current[c] and r['xpts'] is not None and r['xpts']>0 and current[c][0]<=r['gw']<=current[c][1]] for c in CHIPS}; best={c:max((r['xpts'] for r in a),default=1) for c,a in available.items()}
    def distinct(combo):
        w=[r['gw'] for r in combo if r]; return len(w)==len(set(w))
    selected=max((c for c in product(*([*available[c],None] for c in CHIPS)) if distinct(c)),key=lambda combo:sum(r['xpts']/best[c] for c,r in zip(CHIPS,combo) if r)); cards={}
    for c,r in zip(CHIPS,selected):
        w=current[c]; usage,through=chip_usage(s,c,w,start) if w else (None,0); cards[c]={'pick':r,'peak':max(available[c],key=lambda r:r['xpts'],default=None),'usage':usage,'through':through,'expires':w[1] if w else None}
    # All opponents, not a hard-coded watch list. Top 3 player projections per fixture.
    by_fixture={}
    for p,fs in zip(players,fixtures):
        for f in fs:
            if f['estimated_xpts']<=0: continue
            k=f['fixture_id'],p['team']; r=by_fixture.setdefault(k,{'gw':f['gw'],'club':s.teams[p['team']]['name'],'opponent':f['opponent'],'venue':f['venue'],'points':[]}); r['points'].append(f['estimated_xpts'])
    ranked=[{k:v for k,v in r.items() if k!='points'}|{'total':round(sum(sorted(r['points'],reverse=True)[:3]),1)} for r in by_fixture.values() if len(r['points'])>=3]; unique={}
    for r in sorted(ranked,key=lambda r:(-r['total'],r['gw'],r['club'])): unique.setdefault(r['club'],r)
    span=f'GW{start}–{weeks[-1]}' if len(weeks)>1 else f'GW{start}'
    return SimpleNamespace(extra={'weeks':weeks,'span':span,'rows':rows,'cards':cards,'targets':list(unique.values())[:3],'forecast':my_fpl_data.LABEL if master is not None else 'FPL EP NEXT + FORM / MINUTES / FDR ESTIMATES','data_date':s.fetched_at.astimezone(ET).strftime('%d %b %Y'),'sources':[RULES_URL,API] + ([my_fpl_data.SOURCE] if master is not None else [])})


def _telegram_modules():
    return {k:globals()[k] for k in ("FplSnapshot","season_id","positional_history","matchup_percentiles","build_vulnerability","PRIOR_MATCHES","build_chip_strategy","CHIPS")} | {"VULNERABILITY":None,"CHIP_STRATEGY":None}

def _new_context():
    m=_telegram_modules(); boot=fpl_bootstrap(); fixtures=fpl_fixtures(); now=dt.datetime.now(dt.timezone.utc)
    snap=m['FplSnapshot'](boot['elements'],{int(t['id']):t for t in boot['teams']},boot['events'],fixtures,now,total_entries=boot.get('total_players'),chips=tuple(boot.get('chips') or ()),game_config=boot.get('game_config'))
    return m,boot,fixtures,now,snap

def _new_output(folder,im,caption,period,figures,rows):
    root=resolve_out_dir(None); out=root/folder; out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(root)) as td:
        p=Path(td); _portrait_save(im,p/'1.png',rows); _save_text(p/'1.txt',caption); _save_report_metadata(p/'1.metadata.json',period,figures)
        for f in p.iterdir(): f.replace(out/f.name)
    (out/'1.html').unlink(missing_ok=True)

    return _output_paths(out)

def exploit_main():
    m,boot,fixtures,now,snap=_new_context(); period=reporting_period(boot,fixtures)
    completed = latest_completed_gw
    through=completed(snap); gw=snap.gameweek()
    if not through or not gw: raise ValueError('No completed history or future deadline')
    year=int(m['season_id'](snap,now).split('-')[0]); session=requests.Session()
    history=m['positional_history'](snap,through,year,session)
    counts,conceded,minutes,npxg,sources,coverage=history
    ratings=m['matchup_percentiles'](counts,conceded,snap.teams)
    plan=m['build_vulnerability'](m['VULNERABILITY'],snap,now,session,history=history)
    root=resolve_out_dir(None); logo=resolve_logo(DEFAULT_LOGO,root/'_assets'); badges=load_logos(boot,root/'_assets'/'badges')
    im,d=_portrait('OPPONENT EXPLOIT MATRIX',f'GW{gw} fixtures | npxG history through GW{through}',logo)
    rows=[]
    for club in sorted(snap.teams,key=lambda c:snap.teams[c]['short_name']):
        matches=[f for f in fixtures if f.get('event')==gw and club in (f['team_h'],f['team_a']) and not f.get('finished')]
        if not matches: rows.append((club,None,None))
        for f in matches: rows.append((club,f['team_a'] if club==f['team_h'] else f['team_h'],'A' if club==f['team_h'] else 'H'))
    rh=min(56,1120//len(rows));
    if rh<28: raise ValueError('Too many fixture rows')
    # Each position has separate percentile and adjusted npxG columns.
    d.rounded_rectangle((22,227,1058,277),radius=5,fill=NAVY)
    _header_cell(d,'TEAM',25,242,145,20); _header_cell(d,'OPP',175,242,145,20)
    for j,lab in enumerate(('DEF','MID','FWD')): _header_cell(d,lab,325+j*212,230,206,20)
    _header_cell(d,'N',963,242,87,20)
    for j in range(3):
        _header_cell(d,'RATING',325+j*212,254,100,15); _header_cell(d,'npxG',431+j*212,254,100,15)
    for i,(club,opp,v) in enumerate(rows):
        y=280+i*rh; team=snap.teams[club]; d.line((22,y,1058,y),fill='#CBD5E1')
        _club_crest(im,d,badges,team['name'],26,y+3,44,min(46,rh-6)); _txt(d,team['short_name'],74,y+6,91,23,NAVY,True,minimum=14)
        if opp is None: _txt(d,'BLANK / NO FIXTURE',175,y+5,875,22,NAVY,True,'center'); continue
        other=snap.teams[opp]; _club_crest(im,d,badges,other['name'],178,y+3,39,min(44,rh-6)); _txt(d,other['short_name'],220,y+6,61,21,NAVY,True,'center',minimum=13); _txt(d,'H' if v=='A' else 'A',283,y+6,33,20,NAVY,False,'center')
        peers=[c for c in snap.teams if counts[c,v]>0]; n=sum(counts[c,v] for c in peers)
        for j,p in enumerate((2,3,4)):
            x=325+j*212; rating=ratings.get((opp,v,p))
            if rating is None: _txt(d,'N/A',x,y+5,100,20,NAVY,False,'center'); _txt(d,'N/A',x+106,y+5,100,20,NAVY,False,'center'); continue
            prior=sum(conceded[c,v,p] for c in peers)/n; k=m['PRIOR_MATCHES']; rate=(conceded[opp,v,p]+k*prior)/(counts[opp,v]+k)
            bg,fg=_difficulty_style(rating)
            d.rounded_rectangle((x+3,y+2,x+97,y+rh-3),radius=4,fill=bg)
            _txt(d,f'{rating:.0f}',x,y+5,100,25,fg,True,'center'); _txt(d,f'{rate:.2f}',x+106,y+5,100,23,NAVY,True,'center')
        _txt(d,counts[opp,v],963,y+5,87,22,NAVY,True,'center')
    for x in (171,322,428,534,640,746,852,958): d.line((x,250,x,280+len(rows)*rh),fill='#CBD5E1')
    _txt(d,'POSITIONAL ATTACKING TARGETS',25,1435,1030,32,NAVY,True,'center')
    players={p['id']:p for p in boot['elements']}; selected=[]
    fields=[('POS',26,72),('PLAYER',102,278),('PRICE',385,110),('EO%',500,135),('OPP',640,138),('npxG/90',783,132),('RATING',920,132)]
    d.rounded_rectangle((25,1480,1055,1513),radius=5,fill=NAVY)
    for lab,x,w in fields: _header_cell(d,lab,x,1486,w,18)
    for i,pos in enumerate(('DEF','MID','FWD')):
        options=[r for r in plan.extra['rows'] if r['position']==pos]; y=1522+i*63
        d.line((25,y-5,1055,y-5),fill='#CBD5E1'); _txt(d,pos,26,y+7,72,24,NAVY,True,'center')
        if not options: _txt(d,'No verified target',102,y+7,278,22,NAVY,False); continue
        r=max(options,key=lambda r:(r['x']*(.5+r['y']/100),r['x'],r['name'])); selected.append(r); p=players[r['id']]
        vals=[r['name'],f"£{p['now_cost']/10:.1f}m",eo_label(p['id']).removesuffix(' EO'),r['opponent'],f"{r['x']:.2f}",f"{r['y']:.0f}/100"]
        for j,(v,(_,x,w)) in enumerate(zip(vals,fields[1:])):
            fg=NAVY
            if j==5:
                bg,fg=_difficulty_style(r['y']); d.rounded_rectangle((x+4,y+2,x+w-4,y+47),radius=5,fill=bg)
            _txt(d,v,x+2,y+7,w-4,24,fg,j in (0,4,5),'left' if j==0 else 'center',minimum=12)
    for x in (100,382,497,637,780,918): d.line((x,1482,x,1710),fill='#CBD5E1')
    _txt(d,'Rating = league percentile · npxG = adjusted non-penalty xG/match',25,1730,1030,21,NAVY,False,'center',minimum=14)
    _txt(d,'N = venue matches · H/A = player venue',25,1760,1030,18,NAVY,False,'center',minimum=14)
    for j,(lab,key) in enumerate((('EASY 75–100','easy'),('MEDIUM 50–74','medium'),('HARD 25–49','hard'),('HARDEST 0–24','hardest'))):
        x=25+j*260; bg,fg=DIFFICULTY_PALETTE[key]; d.rounded_rectangle((x,1782,x+250,1805),radius=3,fill=bg); _txt(d,lab,x,1784,250,16,fg,True,'center')
    _footer(d,[f'FPL + verified shot archive | linked xG {coverage:.1%}',eo_scope(),'Attacking matchup only; not clean-sheet or total points prediction.'])
    names=', '.join(r['name'] for r in selected); cap=human_caption(f'GW{gw} fixture watch: {names} stand out in the positional attacking screen. The matrix shows which defences allow chances to each position, split by venue.',['FPL','FPLTransfers','PremierLeague'])
    return _new_output('OPPONENT_EXPLOIT',im,cap,period,{'report':'OPPONENT_EXPLOIT','target_gw':gw,'history_through':through,'coverage':coverage,'sources':sources},len(rows))

def _wrap_lines(d,value,width,size,max_lines):
    for fs in range(size,11,-1):
        face=_font(fs); lines=[]; line=''
        for word in str(value).split():
            trial=(line+' '+word).strip()
            if line and d.raw.textlength(trial,font=face)>width*SCALE: lines.append(line); line=word
            else: line=trial
        if line: lines.append(line)
        if len(lines)<=max_lines and all(d.raw.textlength(v,font=face)<=width*SCALE for v in lines): return lines
    raise ValueError('Text cannot fit without truncation: '+str(value))

def chip_main():
    m,boot,fixtures,now,snap=_new_context(); period=reporting_period(boot,fixtures); plan=m['build_chip_strategy'](m['CHIP_STRATEGY'],snap,now,requests.Session()); data=plan.extra
    root=resolve_out_dir(None); im,d=_portrait('FPL CHIP STRATEGY',f"{data['span']} | {data['data_date']} | five-gameweek outlook",resolve_logo(DEFAULT_LOGO,root/'_assets'))
    colors=['#216546','#6A4B8C','#38607F','#8D6421']; names=m['CHIPS']; picks=[]
    for i,((chip,name),c) in enumerate(zip(names.items(),colors)):
        x=25+(i%2)*520; y=239+(i//2)*350; card=data['cards'][chip]; pick=card['pick']; peak=card['peak'];
        d.rounded_rectangle((x,y,x+510,y+335),radius=14,fill='#FAF7EF',outline=c,width=3); d.rounded_rectangle((x+4,y+4,x+506,y+60),radius=10,fill='white',outline=c)
        _txt(d,name.upper(),x+12,y+14,486,35,c,True,'center'); usage=card['usage']; _txt(d,f'{usage:.1f}% entries used' if usage is not None else 'Usage unavailable',x+10,y+80,490,30,NAVY,True,'center'); _txt(d,f"Expiry GW{card['expires']}" if card['expires'] else 'No current chip set',x+12,y+115,239,20,NAVY,False,'center'); _txt(d,f"Usage through GW{card['through']}" if card['through'] else 'Usage scope N/A',x+260,y+115,238,20,NAVY,False,'center'); d.line((x+255,y+109,x+255,y+143),fill='#CBD5E1')
        bg,fg=DIFFICULTY_PALETTE['medium' if pick and pick['conditional'] else 'easy' if pick else 'hard']
        d.rounded_rectangle((x+12,y+153,x+498,y+215),radius=8,fill=bg,outline=NAVY,width=2)

        if pick:
            _txt(d,f"GW{pick['gw']}",x+15,y+164,235,40,fg,True,'center'); _txt(d,f"{pick['xpts']:+.1f} xPts",x+260,y+164,235,40,fg,True,'center'); d.line((x+255,y+156,x+255,y+211),fill='#CBD5E1')
        else: _txt(d,'HOLD',x+15,y+164,480,33,NAVY,True,'center')
        detail=pick['detail'] if pick else 'Wait for an eligible gameweek.'; import textwrap
        for j,line in enumerate(_wrap_lines(d,detail,486,22,3)): _txt(d,line,x+12,y+230+j*25,486,22,NAVY,False,'center',minimum=14)
        if peak: _txt(d,f"Standalone peak: GW{peak['gw']} {peak['xpts']:+.1f}",x+12,y+309,486,23,c,True,'center')
        if pick: picks.append(f"{name} GW{pick['gw']} ({pick['xpts']:+.1f})" + (' if all four play' if pick['conditional'] else ''))
    _txt(d,'CHIP UPLIFT MATRIX (xPts)',25,945,1030,34,GOLD_PREMIUM,True,'center'); weeks=data['weeks']; cw=800/len(weeks)
    d.rounded_rectangle((25,994,1055,1032),radius=5,fill=NAVY)
    _header_cell(d,'CHIP',25,1000,215,27)
    for j,week in enumerate(weeks): _header_cell(d,f'GW{week}',245+j*cw,1000,cw-5,27)
    for i,((chip,name),c) in enumerate(zip(names.items(),colors)):
        y=1040+i*63; _txt(d,name,25,y+14,215,26,c,True); pick=data['cards'][chip]['pick']
        for j,r in enumerate(data['rows'][chip]):
            x=245+j*cw; selected=pick and pick['gw']==r['gw']; bg,fg=_chip_style(r['xpts'],[rr['xpts'] for rr in data['rows'][chip]]); d.rounded_rectangle((x,y,x+cw-5,y+58),radius=7,fill=bg,outline=NAVY if selected else '#CBD5E1',width=4 if selected else 1)
            value=f"{r['xpts']:+.1f}" if r['xpts'] is not None else 'N/A'; expiry=data['cards'][chip]['expires']; value+='*' if expiry and r['gw']>expiry and r['xpts'] is not None else ''; _txt(d,value,x,y+14,cw-5,31,fg,True,'center')
    _txt(d,'Uplift: green best · cyan higher · grey lower/zero · red negative',25,1298,1030,17,NAVY,True,'center',minimum=12)
    _txt(d,'ALL-CLUB FIXTURE TARGETS',25,1324,1030,30,GOLD_PREMIUM,True,'center')
    fixture_cols=[('GW',30,125),('CLUB',160,350),('OPPONENT',515,350),('xPts',870,180)]
    d.rounded_rectangle((25,1358,1055,1387),radius=5,fill=NAVY)
    for lab,x,w in fixture_cols: _header_cell(d,lab,x,1363,w,18)
    for i,r in enumerate(data['targets'][:3]):
        y=1391+i*35; d.line((25,y-3,1055,y-3),fill='#CBD5E1')
        for v,(_,x,w) in zip((f"GW{r['gw']}",r['club'],r['opponent'],f"{r['total']:.1f}"),fixture_cols): _txt(d,v,x,y,w,23,NAVY,True,'center',minimum=13)
    for x in (157,512,867): d.line((x,1360,x,1495),fill='#CBD5E1')
    if not data['targets']: _txt(d,'No qualifying fixtures',25,1370,1030,26,NAVY,False,'center')
    _txt(d,'FORECAST METHOD',25,1515,1030,30,GOLD_PREMIUM,True,'center'); _txt(d,data['forecast'],25,1560,1030,29,NAVY,True,'center')
    for i,s in enumerate(['£100m reference squad · up to one free move/GW','BB = gross bench points before autosubs','One chip per GW · separate scenarios, not additive','* New chip set · check your own eligibility']): _txt(d,s,25,1610+i*43,1030,24,NAVY,False,'center')
    _footer(d,['FPL VORTEX | model estimates, not guaranteed points','Free Hit cannot be used in consecutive GWs.', eo_scope()])
    cap=human_caption(f"{data['span']} chip watch: "+'; '.join(picks)+'. VORTEX estimates for a reference squad. Check your own XI first.',['FPL','FPLChips','PremierLeague'])
    return _new_output('CHIP_STRATEGY',im,cap,period,{'report':'CHIP_STRATEGY','target_gw':snap.gameweek(),'forecast':data['forecast'],'cards':data['cards'],'sources':data['sources']},4)


def _restore_goal_archive(state_path, directory):
    from .syndication import load_journal
    directory.mkdir(parents=True, exist_ok=True)
    for fixture_id, row in load_journal(state_path).items():
        if re.fullmatch(r"[1-9][0-9]{0,8}", fixture_id) and isinstance(row, dict):
            (directory / f"fpl_{fixture_id}.json").write_text(json.dumps(row), encoding="utf-8")


def _persist_goal_archive(state_path, directory):
    from .syndication import load_journal, save_journal
    rows = {}
    for path in directory.glob("fpl_*.json"):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
            if row.get("schema_version") == 2 and row.get("fixture_id") == path.stem[4:]:
                rows[row["fixture_id"]] = row
        except (OSError, ValueError, AttributeError):
            continue
    if rows and rows != load_journal(state_path):
        save_journal(state_path, rows)


def render(report_name, fresh_dir, label, *, goal_archive=None):
    """Produce one self-contained report and return (PNG path, notebook caption, metadata)."""
    global _OUTPUT_ROOT, _BOARD_LABEL, _RUN_BOOT, _RUN_FIXTURES, EO
    if report_name not in REPORT_NAMES or not re.fullmatch(r"(?:#[1-9]\d*|[1-9]\d*/[1-9]\d*)", label):
        raise ValueError("Unknown report or invalid stable edition numbering")
    with _RENDER_LOCK:
        root=Path(fresh_dir).resolve()
        root.mkdir(parents=True, exist_ok=True)
        # Isolate each run even when the caller reuses its parent.
        run=Path(tempfile.mkdtemp(prefix="report-",dir=root))
        archive_dir = run / "_assets" / "gamestate_match_cache" / "verified_fotmob_events"
        archive = Path(goal_archive) if report_name == "GAME_STATE" and goal_archive else None
        _OUTPUT_ROOT, _BOARD_LABEL=run,label
        _RUN_BOOT = _RUN_FIXTURES = EO = None
        try:
            if archive:
                _restore_goal_archive(archive, archive_dir)
            _RUN_BOOT=fpl_bootstrap()
            _RUN_FIXTURES=fpl_fixtures()
            if report_name!="GAME_STATE":
                EO=sample_eo(_RUN_BOOT,run)
            load_fonts(run/"_assets"/"fonts")
            fn=dict(zip(REPORT_NAMES,(main,defcon_main,game_state_main,exploit_main,chip_main)))[report_name]
            result=fn([]) if report_name in REPORT_NAMES[:3] else fn()
            folder=run/report_name
            if not result:
                status=folder/"status.json"
                detail=json.loads(status.read_text()).get("error","") if status.is_file() else ""
                raise ValueError(f"{report_name}: no current report. {detail}")
            image,caption,metadata=folder/"1.png",(folder/"1.txt").read_text().strip(),json.loads((folder/"1.metadata.json").read_text())
            if metadata.get("report")!=report_name or not caption or len(re.findall(r"(?<!\w)#\w+",caption))!=3 or x_len(caption)>280:
                raise ValueError("Notebook caption or metadata contract failed")
            with Image.open(image) as check:
                if check.format!="PNG" or check.size!=(4320,7680):
                    raise ValueError("The report is not a portrait 8K PNG")
                check.verify()
            metadata["eo_sample"]={k:v for k,v in EO.items() if k!="percent"} if EO else None
            metadata["edition_label"]=label
            return image,caption,metadata
        finally:
            _OUTPUT_ROOT = _RUN_BOOT = _RUN_FIXTURES = EO = None
            _BOARD_LABEL = ""
            _template_canvas.cache_clear()
            if archive:
                # Cached goal sequences are revalidated against the current FPL fixture,
                # clubs, kickoff and full-time score before they can enter a report.
                _persist_goal_archive(archive, archive_dir)
