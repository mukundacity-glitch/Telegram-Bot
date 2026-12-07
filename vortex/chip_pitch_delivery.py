"""Publish the original WC-FH pitch graphics with immutable Telegram/Discord receipts."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from .graphic_numbers import graphic_label
from .chip_pitch_slots import CHIP_SLOTS
from .publishing_window import assert_allowed
from .schedule import TIMEZONE, weekly_board_due
from .syndication import NewsPost, load_journal, publish_shared, save_journal

NATIVE_SIZE = (3840, 2160)
# Limit the same image to Discord's ordinary upload size on both destinations.
MAX_BYTES = 10_000_000


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _number_png(original, target, label):
    with Image.open(original) as src:
        if src.format != "PNG" or src.size != NATIVE_SIZE:
            raise ValueError("WC-FH pitch is not the verified original 3840×2160 PNG")
        tags = PngInfo()
        tags.add_text("vortex_graphic_number", label)
        # Preserve original design/pixels; /62 appears in the caption and PNG metadata.
        src.save(target, pnginfo=tags, optimize=True)
    if target.stat().st_size > MAX_BYTES:
        raise ValueError("Original pitch PNG exceeds the shared upload size limit")


def publish(slot, now, *, journal, assets, telegram, discord, expected_gameweek,
            preview=False, audit=None, generator=None):
    slug, title, _, _ = CHIP_SLOTS[slot]
    label = graphic_label(slot)
    when = now.astimezone(TIMEZONE).date()
    identity = f"{when}:{slot}"
    if not preview:
        assert_allowed(now)
        if not weekly_board_due(slot, now):
            raise ValueError("Chip pitch is not due on this Eastern day and time")
        if telegram is None or discord is None:
            raise ValueError("Both Telegram and Discord destinations are required")
    if type(expected_gameweek) is not int or not 1 <= expected_gameweek <= 38:
        raise ValueError("Chip pitch requires a verified official gameweek")
    folder = Path(assets)
    out = folder / f"{when}-{slot}{'-preview' if preview else ''}.png"
    manifest = Path(journal).with_name("chip_pitch_prepared.json")
    prepared = {} if preview else load_journal(manifest)
    prior = {} if preview else load_journal(journal).get(identity, {})
    if identity in prepared:
        record = prepared[identity]
        if not out.is_file() or _digest(out) != record["sha256"]:
            raise ValueError("Missing or changed original WC-FH pitch; reconcile before retry")
        if record["gw"] != expected_gameweek:
            raise ValueError("Prepared pitch is for a different official gameweek")
    else:
        if any(prior.get(k) for k in ("delivered", "discord_delivered", "telegram_send_pending", "discord_send_pending")):
            raise ValueError("Refusing to replace a chip pitch with an existing platform receipt")
        if generator is None:
            from .chip_pitch import render_pitch
            generator = render_pitch
        folder.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=folder) as temp:
            source, meta = generator(slug, Path(temp), expected_gameweek=expected_gameweek)
            if meta.get("gameweek") != expected_gameweek or meta.get("chip") != slug:
                raise ValueError("Approved WC-FH engine returned the wrong chip or gameweek")
            players = meta.get("player_ids") or ()
            if len(players) != 15 or len(set(players)) != 15 or any(type(p) is not int or p <= 0 for p in players):
                raise ValueError("Verified original WC-FH draft must have 15 unique official player IDs")
            temporary = Path(temp) / "numbered.png"
            _number_png(source, temporary, label)
            temporary.replace(out)
        caption = (f"{label} • GW{expected_gameweek} {title} | {when:%d %b %Y}\n\n"
                   "The full 15-player draft, captain and vice-captain are on the pitch. "
                   "Check late team news and your own budget before playing the chip.\n\n"
                   "#FPL #FantasyPremierLeague #" + ("Wildcard" if slug == "wildcard" else "FreeHit"))
        record = {"sha256": _digest(out), "gw": expected_gameweek, "caption": caption,
                  "number": label, "image": out.name}
        if not preview:
            prepared[identity] = record
            save_journal(manifest, prepared)
    if preview:
        print(f"Preview only: {out}")
        return 0
    if audit is not None:
        audit["generated"] = True
    receipts = publish_shared(NewsPost(identity, title, record["caption"], record["gw"], out,
                                       source="FPL VORTEX WC-FH", telegram_document=True),
                              journal, telegram, discord, now_iso=now.isoformat())
    if not receipts.get("delivered") or not receipts.get("discord_delivered"):
        raise RuntimeError("Both WC-FH pitch delivery receipts are required")
    return 0


def needs_runtime(now, journal, *, lookahead_minutes=65):
    from datetime import timedelta
    local = now.astimezone(TIMEZONE)
    due = []
    for key, (_, _, day, hour) in CHIP_SLOTS.items():
        target = local.replace(hour=hour, minute=0, second=0, microsecond=0)
        if day == local.weekday() and target - local <= timedelta(minutes=lookahead_minutes):
            due.append(f"{local.date()}:{key}")
    if not due:
        return False
    journal = Path(journal)
    prepared = load_journal(journal.with_name("chip_pitch_prepared.json"))
    delivery = load_journal(journal)
    return any(key not in prepared and not (delivery.get(key, {}).get("delivered")
                                            or delivery.get(key, {}).get("telegram_send_pending")
                                            or delivery.get(key, {}).get("discord_send_pending"))
               for key in due)


if __name__ == "__main__":
    import argparse
    from datetime import datetime, timezone
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--needs-runtime", action="store_true", required=True)
    options = parser.parse_args()
    raise SystemExit(0 if needs_runtime(datetime.now(timezone.utc),
                                      Path(__file__).resolve().parents[1] / "state" / "deliveries.json") else 1)
