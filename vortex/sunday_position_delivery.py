"""One 8K image, reused unchanged for either platform's retry."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from .delivery_policy import telegram_only, complete as delivery_complete, uncertain as delivery_uncertain, discord_transport, required_platforms
from .fpl import collect_snapshot
from .official_player_media import OfficialPlayerMedia
from .publishing_window import ZONE
from .sunday_position_data import build_sunday_position_watch
from .sunday_position_render import TITLE, image_receipt, render_position_watch
from .syndication import NewsPost, load_journal, publish_shared, save_journal


def _disk_sha(path):
    with path.open("rb") as raw:
        h = sha256()
        for chunk in iter(lambda: raw.read(512 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def publish(*, snapshot, now, key, journal, assets, telegram, discord, preview=False, audit=None):
    local = now.astimezone(ZONE)
    day = local.date().isoformat()
    from .schedule import POSITION_WATCH, weekly_board_due
    if not preview and not weekly_board_due(POSITION_WATCH, now):
        raise ValueError("Position Watch is Tuesday 07:00 Eastern only")
    if not preview and (telegram is None or (discord is None and not telegram_only())):
        raise ValueError("Position Watch requires both Telegram and Discord destinations")

    asset_dir = Path(assets)
    path = asset_dir / f"{day}-sunday-position-watch{'-preview' if preview else ''}.png"
    manifest = Path(journal).with_name("sunday_position_watch.json")
    prepared = {} if preview else load_journal(manifest)
    previous = prepared.get(key)
    deliveries = {} if preview else load_journal(journal)
    prior = deliveries.get(key, {})
    if previous:
        if _disk_sha(path) != previous["image_sha256"]:
            raise ValueError("The original Position Watch image changed; refuse unsafe retry")
        gw, caption = image_receipt(path, day)
    else:
        if any(prior.get(field) for field in (
                "delivered", "discord_delivered", "telegram_send_pending", "discord_send_pending")):
            raise ValueError("Position Watch needs its original prepared image for receipt reconciliation")
        snapshot = snapshot or collect_snapshot()
        media = OfficialPlayerMedia()
        report = build_sunday_position_watch(snapshot, now,
            media_eligible=lambda player, club: media.get(player, club) is not None)
        asset_dir.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="position-watch-", dir=asset_dir) as tmp:
            image = Path(tmp) / path.name
            render_position_watch(report, image, day=day, media=media)
            gw, caption = image_receipt(image, day)
            if gw != report.gw or caption != report.caption:
                raise ValueError("Prepared Position Watch caption or gameweek changed")
            image.replace(path)
        if not preview:
            prepared[key] = {"image_sha256": _disk_sha(path), "gw": gw, "day": day}
            save_journal(manifest, prepared)

    if preview:
        print(f"Local-only 8K Position Watch: {path.name}")
        return 0
    if audit is not None:
        audit["generated"] = True
    receipts = publish_shared(NewsPost(key, TITLE, caption, gw, path,
                              source="Official FPL", telegram_document=True),
                              journal, telegram, discord, send_discord=True, now_iso=now.isoformat())
    if not delivery_complete(receipts):
        raise RuntimeError("Both scheduled Position Watch delivery receipts are required")
    return 0
