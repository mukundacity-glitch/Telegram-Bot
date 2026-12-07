"""Original VORTEX marks and official club badges embedded for offline output."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path

from PIL import Image


def data_uri(data: bytes, mime: str = "image/png") -> str:
    """Embed an image without adding runtime network dependencies to HTML."""
    return f"data:{mime};base64," + base64.b64encode(data).decode()


def background_uri(data: bytes) -> str:
    """Validate the approved raster's geometry and embed its true MIME type."""
    with Image.open(io.BytesIO(data)) as checked:
        mime = {'PNG': 'image/png', 'JPEG': 'image/jpeg'}.get(checked.format)
        if mime is None or checked.width * 9 != checked.height * 16:
            raise ValueError('Approved background must be a 16:9 PNG or JPEG')
        checked.verify()
    return data_uri(data, mime)


def _normalised_background(data: bytes, approved_size: tuple[int, int]) -> str:
    """Pad the pinned original to exact 16:9, extending edge pixels without cropping."""
    with Image.open(io.BytesIO(data)) as source:
        if source.format != "PNG" or source.size != approved_size:
            raise ValueError("Unexpected dimensions or format for approved background")
        image = source.convert("RGB")
    w, h = image.size
    if w * 9 == h * 16:
        return background_uri(data)
    n = max((w + 15) // 16, (h + 8) // 9)
    target_w, target_h = n * 16, n * 9
    x, y = (target_w - w) // 2, (target_h - h) // 2
    expanded = Image.new("RGB", (target_w, h))
    expanded.paste(image, (x, 0))
    if x:
        expanded.paste(image.crop((0, 0, 1, h)).resize((x, h)), (0, 0))
    right = target_w - w - x
    if right:
        expanded.paste(image.crop((w - 1, 0, w, h)).resize((right, h)), (x + w, 0))
    canvas = Image.new("RGB", (target_w, target_h))
    canvas.paste(expanded, (0, y))
    if y:
        canvas.paste(expanded.crop((0, 0, target_w, 1)).resize((target_w, y)), (0, 0))
    bottom = target_h - h - y
    if bottom:
        canvas.paste(expanded.crop((0, h - 1, target_w, h)).resize((target_w, bottom)), (0, y + h))
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return background_uri(buf.getvalue())


def load(client, root: Path, teams: list[dict], config: dict) -> dict:
    """Load pinned repo artwork; only club badges can require an external fetch."""
    root.mkdir(parents=True, exist_ok=True)
    name = config["background_template_name"]
    expected = config["background_template_sha256"]
    repo_template = Path(__file__).with_name(name)
    cached = root / name
    explicit = os.getenv("FPL_FDR_BACKGROUND_TEMPLATE")
    if repo_template.is_file():
        path, source = repo_template, "repository"
    elif explicit:
        path, source = Path(explicit), "manual"
    elif cached.is_file():
        path, source = cached, "cache"
    else:
        raise RuntimeError("Approved background template missing")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Approved background template checksum mismatch")
    assets = {"background": _normalised_background(data, tuple(config["background_template_size"]))}
    if path != cached:
        cached.write_bytes(data)
    receipt = {
        "background_sha256": expected,
        "background_source": name,
        "background_origin": source,
        "badges": [],
    }
    assets["badges"] = {}
    for team in teams:
        url = f"https://resources.premierleague.com/premierleague/badges/50/t{int(team['code'])}.png"
        cached = root / f"badge-{team['code']}.png"
        try:
            badge = cached.read_bytes() if cached.exists() else client.request(url, binary=True)
            Image.open(io.BytesIO(badge)).verify()
            cached.write_bytes(badge)
            assets["badges"][str(team["id"])] = data_uri(badge)
            receipt["badges"].append({"team_id": team["id"], "url": url, "sha256": hashlib.sha256(badge).hexdigest()})
        except (RuntimeError, OSError, ValueError):
            receipt["badges"].append({"team_id": team["id"], "url": url, "status": "abbreviation fallback"})
    (root / "asset_receipt.json").write_text(json.dumps(receipt, indent=2))
    return assets
