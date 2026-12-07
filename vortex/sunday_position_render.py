"""The one Sunday Position Watch board on the untouched approved 8K template."""
from __future__ import annotations

from datetime import timezone
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, PngImagePlugin

from .graphic_numbers import graphic_label

ROOT = Path(__file__).resolve().parents[1]
MASTER = ROOT / "file_00000000960081f586618cb9ff52c91e.png"
MASTER_SHA = "1e408d02cf1b5f64a014c6c4e4350784c4b9223c0b08af54f62ec2e935ee0f38"
TITLE = "SUNDAY POSITION WATCH"
SIZE = (7680, 4320)
SCALE = 4
MAX_BYTES = 19_000_000
POSITIONS = (("MID", 4), ("DEF", 4), ("GK", 2), ("FWD", 3))
PALETTE = ("#49e8fb", "#bba5ff", "#79edba", "#ffd980")
WHITE, LIGHT, DIM = "#f8fcff", "#c6e3fb", "#a1b7d1"
PANEL, CARD, STROKE = "#071427", "#10223c", "#34526e"
DISPLAY_FONT = ROOT / "assets/fonts/barlow-condensed/BarlowCondensed-Bold.ttf"


def edition() -> str:
    return graphic_label("form-minutes-targets")


@lru_cache(maxsize=40)
def _font(px: int, bold: bool):
    name = str(DISPLAY_FONT) if bold else "DejaVuSans.ttf"
    return ImageFont.truetype(name, px * SCALE)


def _rect(box):
    return tuple(round(n * SCALE) for n in box)


def _panel(draw, box, color, *, outline=None, radius=13):
    draw.rounded_rectangle(_rect(box), radius=radius * SCALE, fill=color,
                           outline=outline, width=SCALE if outline else 1)


def _text(draw, xy, text, size, max_width, *, color=WHITE, bold=False, anchor="lt"):
    width = max_width * SCALE
    while size >= 12:
        font = _font(size, bold)
        if draw.textlength(text, font=font) <= width:
            draw.text(_rect(xy), text, font=font, fill=color, anchor=anchor)
            return
        size -= 1
    # Avoid overflowing the card or replacing a player identity with hard crop.
    font = _font(12, bold)
    value = text
    while value and draw.textlength(value + "…", font=font) > width:
        value = value[:-1]
    draw.text(_rect(xy), value + "…", font=font, fill=color, anchor=anchor)


def _tag(draw, xy, text, fill, *, width=87):
    x, y = xy
    _panel(draw, (x, y, x + width, y + 30), fill, radius=8)
    _text(draw, (x + width / 2, y + 15), text, 15, width - 10, bold=True,
          anchor="mm", color="#071120")


def _fixture(draw, x, y, row):
    palette = {1: "#93f9c3", 2: "#6eeaaf", 3: "#b9e6ff", 4: "#ffc091", 5: "#ffa4b9"}
    label = f"{row.opponent} ({row.venue}) · FDR {row.fdr}"
    _tag(draw, (x, y), label, palette.get(row.fdr, LIGHT), width=144)


def _card(image, draw, box, pick, accent, rank, media):
    x, y, right, bottom = box
    width = right - x
    pair = media.get(pick.photo_code, pick.team_code)
    if pair is None:
        raise ValueError("Position card requires both the correct official portrait and current club crest")
    portrait, badge = pair
    _panel(draw, box, CARD, outline=STROKE)
    _tag(draw, (x + 13, y + 14), f"{rank:02d}", accent, width=44)
    _text(draw, (x + 68, y + 14), pick.name, 29, width - 187, bold=True)
    _text(draw, (x + 68, y + 49), f"{pick.team}  ·  {pick.price}  ·  {pick.ownership:.1f}% owned",
          16, width - 181, color=LIGHT)
    played = "/".join(str(n) for n in pick.recent_minutes)
    if pick.metric_value is None:
        metric = f"{pick.metric_label} not listed"
    elif isinstance(pick.metric_value, int):
        metric = f"{pick.metric_value} {pick.metric_label}"
    else:
        metric = f"{pick.metric_value:.2f} {pick.metric_label}"
    _text(draw, (x + 15, y + 81), f"{pick.recent_points} pts  ·  {metric}",
          25, width - 127, color=accent, bold=True)
    _text(draw, (x + 15, y + 113), f"Form {pick.form:.1f}  ·  Recent minutes {played}",
          17, width - 127, color=LIGHT)
    if not pick.fixtures:
        raise ValueError("Position card requires a verified upcoming fixture")
    for offset, item in enumerate(pick.fixtures[:2]):
        _fixture(draw, x + 15 + offset * 150, y + 146, item)
    if len(pick.fixtures) > 2:
        raise ValueError("Unexpected number of official round fixtures")
    portrait = ImageOps.contain(portrait.crop(portrait.getbbox()), _rect((102, 142)), Image.Resampling.LANCZOS)
    tip_x = (right - 61) * SCALE
    image.paste(portrait, (round(tip_x - portrait.width / 2), round((y + 168) * SCALE - portrait.height)), portrait)
    badge = ImageOps.contain(badge, _rect((34, 34)), Image.Resampling.LANCZOS)
    pos = _rect((right - 45, y + 12))
    image.paste(badge, pos, badge)


def render_position_watch(report, target: Path, *, day: str, media) -> Path:
    """Render editable regions only; source header marks/footer stay untouched."""
    if tuple((s.position, len(s.players)) for s in report.sections) != POSITIONS:
        raise ValueError("Sunday 8K position board requires 4 MID, 4 DEF, 2 GK and 3 FWD")
    if len({p.player_id for s in report.sections for p in s.players}) != 13:
        raise ValueError("The combined board requires thirteen distinct players")
    if not report.caption.strip() or len(report.caption) > 1024:
        raise ValueError("Sunday position caption does not fit both platforms")
    if sha256(MASTER.read_bytes()).hexdigest() != MASTER_SHA:
        raise ValueError("User's approved dark board template checksum mismatch")
    with Image.open(MASTER) as source:
        if source.size != (1672, 941):
            raise ValueError("Unexpected approved template dimensions")
        image = source.convert("RGB").resize(SIZE, Image.Resampling.LANCZOS)

    draw = ImageDraw.Draw(image)
    _text(draw, (960, 86), f"{edition()}  ·  {TITLE}", 47, 940, color=WHITE, bold=True, anchor="mm")
    stamp = report.data_at.astimezone(timezone.utc).strftime("%d %b %Y %H:%M UTC")
    _text(draw, (960, 139), f"GW{report.gw} FIXTURE WATCH  ·  OFFICIAL FORM THROUGH GW{report.through_gw}  ·  {stamp}",
          19, 1570, color=LIGHT, bold=True, anchor="mm")

    for idx, (section, accent) in enumerate(zip(report.sections, PALETTE, strict=True)):
        left = 49 + 459 * idx
        right = left + 444
        pen = _rect((left, 172, right, 208))
        draw.rounded_rectangle(pen, radius=11 * SCALE, fill=accent)
        _text(draw, ((left + right) / 2, 190), section.title.upper(), 21, 420,
              bold=True, anchor="mm", color="#071120")
        count = len(section.players)
        # Use remaining height on grouped sections without sacrificing metric size.
        for j, player in enumerate(section.players):
            start = 220 + j * 180
            _card(image, draw, (left, start, right, start + 177), player, accent, j + 1, media)
        if count < 4:
            note = "Official saves across the last three played matches" if section.position == "GK" else "Official xG + xA across the last three played matches"
            _text(draw, (left + 14, 234 + count * 180), note, 18, 415, color=LIGHT)
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("vortex_graphic_number", edition())
    metadata.add_text("vortex_position_caption", report.caption)
    metadata.add_text("vortex_position_date", day)
    metadata.add_text("vortex_position_gw", str(report.gw))
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, format="PNG", pnginfo=metadata, optimize=True)
    if target.stat().st_size > MAX_BYTES:
        raise ValueError("Preserving this 8K PNG would exceed the shared attachment cap")
    return target


def image_receipt(path: Path, day: str) -> tuple[int, str]:
    if not path.is_file() or not 500 <= path.stat().st_size <= MAX_BYTES:
        raise ValueError("Original 8K Position Watch PNG is missing or too large")
    with Image.open(path) as image:
        caption = image.info.get("vortex_position_caption")
        gw = image.info.get("vortex_position_gw")
        if (image.format != "PNG" or image.size != SIZE
                or image.info.get("vortex_graphic_number") != edition()
                or image.info.get("vortex_position_date") != day
                or not isinstance(caption, str) or not 1 <= len(caption.strip()) <= 1024
                or not isinstance(gw, str) or not gw.isdecimal() or not 1 <= int(gw) <= 38):
            raise ValueError("Original 8K Position Watch failed identity or image verification")
        image.verify()
    return int(gw), caption
