"""Render the ten-card stats edition on the original blue broadcast master."""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps
import requests

from .brand_footer import MASTER, verify_exact_master
from .content import Content
from .matchup import _media
from .minimal_theme import CYAN, INK, MUTED, social_footer
from .render import _fit_text, _player_image, font


def render_daily_stats(content: Content, output: Path, session: requests.Session) -> Path:
    if len(content.cards) != 10:
        raise ValueError("The stats graphic requires exactly ten verified facts")
    verify_exact_master()
    with Image.open(MASTER) as master:
        canvas = master.convert("RGB").resize((1920, 1080), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(canvas, "RGBA")
    draw.text((960, 29), content.title, fill=INK, font=font(47), anchor="mm",
              stroke_width=2, stroke_fill="#06142c")
    draw.polygon([(626, 75), (1320, 75), (1294, 124), (600, 124)],
                 fill=(6, 26, 65, 255), outline=CYAN, width=2)
    draw.text((960, 100), content.kicker, fill=INK, font=font(28), anchor="mm")

    # Download each official crest once. The verified club code remains
    # available as a short club label when the image CDN is unavailable.
    team_codes = sorted({card.team_code for card in content.cards if card.team_code})
    photo_codes = sorted({card.photo_code for card in content.cards if card.photo_code})
    with ThreadPoolExecutor(max_workers=8) as workers:
        futures = {code: workers.submit(_media, session, code, "crest", {})
                   for code in team_codes}
        portraits = {code: workers.submit(_player_image, session, code) for code in photo_codes}
        crests = {code: future.result() for code, future in futures.items()}
        photos = {code: future.result() for code, future in portraits.items()}

    for index, card in enumerate(content.cards):
        row, col = divmod(index, 5)
        x, y = 71 + 359 * col, 148 + 418 * row
        right, bottom = x + 341, y + 397
        points = [(x + 18, y), (right - 16, y), (right, y + 16),
                  (right, bottom - 16), (right - 16, bottom), (x, bottom), (x, y + 18)]
        draw.polygon(points, fill=(5, 19, 47, 244), outline=(23, 153, 223), width=2)
        draw.line([(x + 18, y), (right - 16, y), (right, y + 16)], fill=CYAN, width=3)
        draw.polygon([(x + 18, y), (x + 74, y), (x + 59, y + 50), (x, y + 50), (x, y + 18)],
                     fill=CYAN)
        draw.text((x + 35, y + 25), f"{index + 1:02d}", fill="#04172c", font=font(27), anchor="mm")
        draw.text((x + 81, y + 26), card.label.upper(), fill=INK,
                  font=_fit_text(draw, card.label.upper(), 246, 24, 17), anchor="lm")

        crest = crests.get(card.team_code)
        photo = photos.get(card.photo_code)
        if photo is not None:
            portrait = ImageOps.contain(photo, (134, 134), Image.Resampling.LANCZOS)
            canvas.paste(portrait, (x + 149 - portrait.width // 2, y + 184 - portrait.height), portrait)
            if crest is not None:
                badge = ImageOps.contain(crest, (67, 67), Image.Resampling.LANCZOS)
                canvas.paste(badge, (x + 231, y + 111), badge)
        elif crest is not None:
            badge = ImageOps.contain(crest, (108, 108), Image.Resampling.LANCZOS)
            canvas.paste(badge, (x + (341 - badge.width) // 2, y + 113 - badge.height // 2), badge)
        else:
            draw.text((x + 171, y + 113), card.subtitle, fill=MUTED, font=font(43), anchor="mm")
        draw.text((x + 171, y + 203), card.headline, fill=INK, anchor="mm",
                  font=_fit_text(draw, card.headline, 300, 36))
        draw.rounded_rectangle((x + 18, y + 237, right - 18, y + 346), radius=11,
                               fill=(6, 36, 76), outline=(35, 102, 152), width=2)
        value, detail = card.fields
        family = (card.metrics or {}).get("family")
        colors = {"Attack": "#89f5f7", "Defence": "#ffda88", "FPL returns": "#b5c7ff"}
        accent = colors.get(str(family), CYAN)
        if family:
            draw.text((x + 171, y + 260), str(family).upper(), fill=accent,
                      anchor="mm", font=font(19))
        draw.text((x + 171, y + (307 if family else 291)), value, fill=accent, anchor="mm",
                  font=_fit_text(draw, value, 286, 60))
        draw.text((x + 171, y + 370), detail, fill=MUTED, anchor="mm",
                  font=_fit_text(draw, detail, 297, 25, 18))

    social_footer(canvas, os.getenv("FPL_TELEGRAM_HANDLE", ""), os.getenv("FPL_DISCORD_HANDLE", ""))
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = output.with_suffix(".tmp.png")
    canvas.save(staging, "PNG", optimize=True)
    staging.replace(output)
    return output


WEEKLY_SIZE = (7680, 4320)
WEEKLY_MAX_BYTES = 19_000_000
_WEEKLY_SCALE = 4


def _weekly_font(size: int, *, bold: bool = True):
    """Lato where provisioned, falling back to existing local type; never fetch fonts."""
    from PIL import ImageFont
    for name in (("Lato-Heavy.ttf", "DejaVuSans-Bold.ttf") if bold
                 else ("Lato-Semibold.ttf", "DejaVuSans.ttf")):
        try:
            return ImageFont.truetype(name, size * _WEEKLY_SCALE)
        except OSError:
            continue
    return font(size * _WEEKLY_SCALE, bold)


def render_weekly_stats(content: Content, output: Path, media) -> Path:
    """Native 8K type and cards; apply approved raster marks without recropping."""
    from functools import lru_cache
    from PIL.PngImagePlugin import PngInfo
    from .graphic_numbers import updated_label

    photos = [(card.photo_code, card.team_code) for card in content.cards]
    if len(photos) != 10 or len({code for code, _ in photos}) != 10 or any(
        not code or not team or not media.get((code, team)) for code, team in photos
    ):
        raise ValueError("Ten distinct official portraits and current club crests required")
    verify_exact_master()
    with Image.open(MASTER) as master:
        canvas = master.convert("RGB").resize(WEEKLY_SIZE, Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(canvas)
    rgba = _WEEKLY_SCALE

    def xy(*values):
        return tuple(int(value * rgba) for value in values)

    @lru_cache(maxsize=None)
    def face(size, bold, display):
        if display:
            from PIL import ImageFont
            barlow = MASTER.parents[1] / "fonts" / "barlow-condensed" / "BarlowCondensed-Bold.ttf"
            return ImageFont.truetype(str(barlow), size * _WEEKLY_SCALE)
        return _weekly_font(size, bold=bold)

    def write(value, x, y, max_width, size, floor, color, *, bold=True, anchor="mm", display=False):
        value = str(value)
        for current in range(size, floor - 1, -1):
            chosen = face(current, bold, display)
            if draw.textlength(value, font=chosen) <= max_width * rgba:
                draw.text(xy(x,y), value, fill=color, font=chosen, anchor=anchor)
                return
        raise ValueError(f"Weekly Stats text overflow: {value}")

    def inset(art, x, y, width, height):
        art = ImageOps.contain(art.convert("RGBA"), xy(width, height), Image.Resampling.LANCZOS)
        canvas.paste(art, (x * rgba + (width * rgba - art.width) // 2,
                           y * rgba + (height * rgba - art.height) // 2), art)

    white, quiet = "#F3F8FF", "#BDD1E8"
    label = updated_label("daily_stats")
    write(content.title, 960, 39, 1080, 58, 44, white, display=True)
    write(label, 1535, 41, 120, 33, 26, "#83EAF9", display=True)
    draw.rounded_rectangle(xy(655, 101, 1265, 137), radius=14 * rgba,
                           fill="#071D3D", outline="#3F739A", width=rgba)
    write(content.kicker, 960, 118, 575, 24, 19, quiet, bold=False)

    accents = {"Attack": "#8AF0FF", "Defence": "#FFD780", "FPL returns": "#C4CBFF"}
    for index, card in enumerate(content.cards):
        row, col = divmod(index, 5)
        x, y = 64 + 362 * col, 153 + 419 * row
        right, bottom = x + 344, y + 393
        family = (card.metrics or {}).get("family")
        if family not in accents:
            raise ValueError("Unknown Weekly Stats family")
        accent = accents[family]
        draw.rounded_rectangle(xy(x,y,right,bottom), radius=19 * rgba,
                               fill="#091A37", outline="#304F76", width=2 * rgba)
        draw.rounded_rectangle(xy(x+18,y+15,x+62,y+48), radius=12 * rgba, fill=accent)
        write(f"{index+1:02d}", x+40, y+31, 33, 21, 17, "#07162B")
        write(card.label.upper(), x+75, y+31, 249, 30, 17, white, anchor="lm", display=True)
        draw.line(xy(x+18,y+57,right-18,y+57), fill="#304F76", width=rgba)

        portrait, crest = media[(card.photo_code, card.team_code)]
        inset(portrait, x+31, y+63, 203, 131)
        inset(crest, x+249, y+99, 66, 66)
        write(card.headline, x+172, y+215, 311, 37, 25, white)
        write(card.subtitle, x+172, y+245, 310, 23, 17, quiet, bold=False)

        draw.rounded_rectangle(xy(x+18,y+267,right-18,y+375), radius=13 * rgba,
                               fill="#11284B")
        value, detail = card.fields
        write(value, x+37, y+317, 129, 63, 42, accent, anchor="lm", display=True)
        draw.line(xy(x+162,y+286,x+162,y+354), fill="#355279", width=rgba)
        write(family.upper(), x+179, y+305, 133, 19, 16, accent, anchor="lm")
        write(detail, x+179, y+334, 133, 19, 15, quiet, bold=False, anchor="lm")

    social_footer(canvas, os.getenv("FPL_TELEGRAM_HANDLE", ""), os.getenv("FPL_DISCORD_HANDLE", ""))
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = output.with_suffix(".tmp.png")
    metadata = PngInfo()
    metadata.add_text("vortex_graphic_number", label)
    try:
        canvas.save(staging, "PNG", pnginfo=metadata, optimize=True)
        if staging.stat().st_size > WEEKLY_MAX_BYTES:
            raise ValueError("Weekly Stats 8K PNG exceeds the shared attachment limit")
        staging.replace(output)
    finally:
        staging.unlink(missing_ok=True)
    return output
