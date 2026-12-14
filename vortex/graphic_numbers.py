"""Permanent Telegram graphic IDs, independent of posting order."""
import os
from pathlib import Path
from .chip_pitch_slots import CHIP_SLOTS
from shutil import copyfile
from PIL import Image, ImageDraw, ImageFont
from PIL.PngImagePlugin import PngInfo

from .notebook_slots import SLOTS as NOTEBOOK_EDITIONS

PRESS_REPORT_KEY = 'verified-press-availability'  # stable edition identity

CATALOG = (
    'elite', 'daily_stats', 'form-minutes-targets',
    *(slot.key for slot in NOTEBOOK_EDITIONS),
    *CHIP_SLOTS,
    'review', 'sell', PRESS_REPORT_KEY, 'monday-defence-watch',
    'vortex-captain', 'price-prediction', 'chip-strategy',
    'passing-creators', 'bonus-magnets', 'top-100k-ownership', 'assists-vs-shot-quality',
    'chance-creators', 'captaincy-comparison', 'value-board', 'start-bench-board',
    'final-gameweek-news', 'market-trends-next-five',
    *(f'weekly-analysis-{day}' for day in range(2, 8)),
    *(f'afternoon-rotation-{day}' for day in range(2, 8)),
    *(f'scouting-rotation-{day}' for day in range(2, 8)),
    'tuesday-set-pieces', 'wednesday-predicted-xg',
    'friday-rotation-planner', 'saturday-fdr-grid', 'sunday-chance-watch',
    'news-rotation-planner',
)


# #4 and #5 now start the five notebook boards. Old #9 and #10 are
# retired without moving any number from #11 onward.
RESERVED_CATALOG = frozenset({'friday-rotation-planner'})
ACTIVE_CATALOG = tuple(key for key in CATALOG if key not in RESERVED_CATALOG)

# Keep all historical positions (including the retired #48) immutable.
# Append new identities only. Native scheduler validation still uses its own
# original catalogue because supplemental reports have different release gates.
CUTOVER_CATALOG = ("most-transferred-in", "team-decision-desk")
MIGRATED_REPORT_KEYS = {
    "projected_pre": "migrated-projected-pre",
    "players": "migrated-players",
    "availability_after": "migrated-availability-after",
    "availability_28h": "migrated-availability-28h",
    "projected_after": "migrated-projected-after",
    "manager_review": "migrated-manager-review",
    "wildcard": "migrated-wildcard",
    "price": "migrated-confirmed-price",
    "six_differentials": "migrated-six-differentials",
}
NUMBERED_CATALOG = CATALOG + CUTOVER_CATALOG + tuple(MIGRATED_REPORT_KEYS.values())
NUMBERED_ACTIVE_CATALOG = frozenset(NUMBERED_CATALOG) - RESERVED_CATALOG

def graphic_label(key):
    """The same edition has the same numerator even if its time moves."""
    return f"{NUMBERED_CATALOG.index(key) + 1}/{len(NUMBERED_CATALOG)}"


# The refreshed series is numbered independently of the existing catalogue.
# IDs and legacy labels remain stable for receipts, archives and other posts.
UPDATED_POSTS = (
    "elite", "daily_stats", "form-minutes-targets",
    *(slot.key for slot in NOTEBOOK_EDITIONS),
    "wildcard-pitch", "free-hit-pitch", "migrated-confirmed-price", "price-prediction",
    "news-rotation-planner", "mini-league-buy-hold",
    "wed-fixture-guide", "wed-most-sold", "wed-team-desk",
    "thu-ball-box", "thu-bonus", "thu-goalkeepers",
    "thu-injuries", "thu-transfer-decisions", "fri-season-against", "fri-fh-spotlight",
    "fri-transfer-radar", "fri-fixture-run", "fri-keeper-spotlight",
    "confirmed-transfer-desk", "deadline-market-forecast",  # Event-driven #28 and #29.
    "sun-defcon-attack", "sun-suspension-watch", "sun-rank-climb",
)


# Retain historic numbers/labels for receipts; retired editions cannot enter the live queue.
RETIRED_UPDATED_NUMBERS = frozenset({12})
ACTIVE_UPDATED_NUMBERS = frozenset(range(1, len(UPDATED_POSTS) + 1)) - RETIRED_UPDATED_NUMBERS


def updated_label(key):
    return f"{UPDATED_POSTS.index(key) + 1}/{len(UPDATED_POSTS)}"


def refreshed_only():
    return os.getenv("FPL_REFRESHED_ONLY", "").lower() == "true"


def graphic_key(edition, weekday, series_day=None, page=0):
    if edition in ('afternoon-rotation', 'scouting-rotation') and weekday:
        return f'{edition}-{weekday + 1}'
    if edition == 'weekly-analysis' and series_day in range(2, 8):
        return f'{edition}-{series_day}'
    return edition if edition in NUMBERED_ACTIVE_CATALOG else None


def stamp(path, key, destination=None, *, required=False):
    """Reserve a header above the complete artwork and keep the upload dimensions."""
    path = Path(path)
    # Uncatalogued custom artwork never receives a scheduled edition number.
    if key not in NUMBERED_ACTIVE_CATALOG:
        if required:
            raise ValueError(f'No permanent graphic number registered for {key!r}')
        return path
    label = updated_label(key) if key in UPDATED_POSTS else graphic_label(key)
    target = Path(destination) if destination is not None else path
    with Image.open(path) as source:
        if source.info.get('vortex_graphic_number') == label:
            if target != path:
                target.parent.mkdir(parents=True, exist_ok=True)
                copyfile(path, target)
            return target
        width, height = source.size
        band = max(32, round(min(width, height) * .045))
        previous = source.info.get('vortex_graphic_number')
        if previous and isinstance(previous, str):
            # Existing VORTEX numbering already reserved the header. Replace
            # that band in place, never shrink a previously stamped image.
            parts = previous.split('/')
            if previous.startswith('#') and previous[1:].isdigit() and key in UPDATED_POSTS:
                parts = [previous[1:], str(len(UPDATED_POSTS))]
            if len(parts) != 2 or not all(part.isdecimal() for part in parts) or not 1 <= int(parts[0]) <= int(parts[1]):
                raise ValueError('Invalid prior VORTEX graphic number')
            frame = source.convert('RGB')
            ImageDraw.Draw(frame).rectangle((0, 0, width-1, band-1), fill='#090e28')
        else:
            art_height = height - band
            art_width = max(1, round(width * art_height / height))
            frame = Image.new('RGB', source.size, '#090e28')
            art = source.convert('RGBA').resize((art_width, art_height), Image.Resampling.LANCZOS)
            frame.paste(art, ((width-art_width)//2, band), art)
    draw = ImageDraw.Draw(frame)
    font = ImageFont.truetype('DejaVuSans-Bold.ttf', round(band * .70))
    draw.text((width-16, band//2), label, font=font, anchor='rm', fill='#87f9ff')
    info = PngInfo()
    info.add_text('vortex_graphic_number', label)
    target.parent.mkdir(parents=True, exist_ok=True)
    frame.save(target, format='PNG', pnginfo=info)
    return target
