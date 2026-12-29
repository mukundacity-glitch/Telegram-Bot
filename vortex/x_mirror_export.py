"""Optional artifact-only outbox for the separate X publisher.

No network, credentials or platform behavior here. Only fully acknowledged
numbered editions reach this outbox, and an artifact failure never fails a send.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .telegram_copy import fit_copy

NUMBER = re.compile(r"^\s*(?:\*\*)?([1-9][0-9]{0,2})/([1-9][0-9]{0,2})(?!\d)")
PNG = b"\x89PNG\r\n\x1a\n"
MAX_GRAPHIC = 20_000_000


def _utc(raw: str) -> str:
    parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Missing timezone")
    return parsed.astimezone(timezone.utc).isoformat()


def _write(root: Path, identity: str, images, caption: str, rows) -> None:
    if not identity or len(identity) > 240 or not images or len(images) != len(rows):
        return
    visible = fit_copy(caption)
    number = NUMBER.match(visible)
    if (not number or int(number.group(1)) > int(number.group(2))
            or any(not row.get("delivered") or
                         row.get("telegram_verification_source") != "telegram-bot-api" for row in rows)):
        return
    ids = [row.get("telegram_message_id") for row in rows]
    if any(type(mid) is not int or mid <= 0 for mid in ids) or len(set(ids)) != len(ids):
        return
    if any(row.get("telegram_delivery_format") == "inline-photo-and-text" and
           (type(row.get("telegram_text_message_id")) is not int or row["telegram_text_message_id"] <= 0)
           for row in rows):
        return
    delivered_at = max(_utc(row["telegram_delivered_at"]) for row in rows)
    digest = hashlib.sha256(identity.encode()).hexdigest()
    root.mkdir(parents=True, exist_ok=True)
    target = root / digest
    if target.exists():
        return
    with tempfile.TemporaryDirectory(prefix="verified-x-", dir=root.parent) as tmp:
        stage = Path(tmp) / "ready"
        stage.mkdir()
        graphics = []
        for index, source in enumerate(images, 1):
            image = Path(source)
            if not image.is_file() or not 500 <= image.stat().st_size <= MAX_GRAPHIC:
                raise ValueError("Missing or oversized graphic")
            name = f"graphic-{index}.png"
            dest = stage / name
            shutil.copyfile(image, dest)
            raw = dest.read_bytes()
            if not raw.startswith(PNG):
                raise ValueError("Non-PNG graphic")
            graphics.append({"file": name, "sha256": hashlib.sha256(raw).hexdigest()})
        record = {
            "schema": 1,
            "identity": identity,
            "edition": int(number.group(1)),
            "series_total": int(number.group(2)),
            "telegram_message_ids": ids,
            "telegram_delivered_at": delivered_at,
            "caption": visible,
            "caption_sha256": hashlib.sha256(visible.encode()).hexdigest(),
            "graphics": graphics,
        }
        (stage / "edition.json").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        os.replace(stage, target)


def export_confirmed(identity, images, caption, rows):
    root = os.getenv("FPL_X_MIRROR_EXPORT_DIR")
    if not root:
        return
    try:
        _write(Path(root), identity, images, caption, rows)
    except Exception as exc:
        # Never change Telegram success, retries, or Discord delivery; never log copy/paths.
        print(f"::warning::X mirror export unavailable ({type(exc).__name__}); Telegram delivery is unchanged")
