"""Publish the original WC-FH pitch graphics with immutable Telegram/Discord receipts."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from zoneinfo import ZoneInfo
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from .delivery_policy import telegram_only, complete as delivery_complete, uncertain as delivery_uncertain, discord_transport, required_platforms
from .graphic_numbers import updated_label
from .chip_pitch_slots import CHIP_SLOTS
from .publishing_window import assert_allowed
from .schedule import TIMEZONE, weekly_board_due
from .syndication import NewsPost, load_journal, publish_shared, save_journal

ROOT = Path(__file__).resolve().parents[1]
MAX_PREPARED_AGE = timedelta(hours=1)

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
            preview=False, audit=None, generator=None, prepare_only=False, clock=None, snapshot=None):
    slug, title, _, _, _ = CHIP_SLOTS[slot]
    label = updated_label(slot)
    when = now.astimezone(TIMEZONE).date()
    identity = f"{when}:{slot}"
    if not preview and not prepare_only:
        assert_allowed(now)
        if not weekly_board_due(slot, now):
            raise ValueError("Chip pitch is not due on this Eastern day and time")
        if telegram is None or (discord is None and not telegram_only()):
            raise ValueError("Both Telegram and Discord destinations are required")
    if type(expected_gameweek) is not int or not 1 <= expected_gameweek <= 38:
        raise ValueError("Chip pitch requires a verified official gameweek")
    folder = Path(assets)
    out = folder / f"{when}-{slot}{'-preview' if preview else ''}.png"
    manifest = Path(journal).with_name("chip_pitch_prepared.json")
    prepared = {} if preview else load_journal(manifest)
    prior = {} if preview else load_journal(journal).get(identity, {})
    # A delayed or repeated preparation job can rebuild expired, unsent art.
    # Never replace bytes once either platform has accepted (or may have accepted) them.
    if prepare_only and identity in prepared:
        record = prepared[identity]
        if not prepared_current(record, out, now, expected_gameweek):
            if any(prior.get(k) for k in ("delivered", "discord_delivered", "telegram_send_pending",
                                         "discord_send_pending", "telegram_photo_message_id")):
                raise ValueError("Refusing to rebuild a chip pitch with an existing platform receipt")
            prepared.pop(identity)
    if identity in prepared:
        record = prepared[identity]
        if not out.is_file() or _digest(out) != record["sha256"]:
            raise ValueError("Missing or changed original WC-FH pitch; reconcile before retry")
        if record["gw"] != expected_gameweek:
            raise ValueError("Prepared pitch is for a different official gameweek")
        at = datetime.fromisoformat(record["prepared_at"]).astimezone(timezone.utc)
        if not timedelta(0) <= now.astimezone(timezone.utc) - at <= MAX_PREPARED_AGE:
            raise ValueError("Prepared pitch aged past its one-hour freshness limit")
    else:
        if any(prior.get(k) for k in ("delivered", "discord_delivered", "telegram_send_pending", "discord_send_pending")):
            raise ValueError("Refusing to replace a chip pitch with an existing platform receipt")
        if not (preview or prepare_only or generator):
            raise ValueError("The isolated fresh WC-FH pitch build has not completed")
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
                  "number": label, "image": out.name,
                  "prepared_at": (clock() if clock else now).isoformat(),
                  "checked_deadline": meta.get("deadline"), "player_facts": meta.get("player_facts")}
        if meta.get("hub"):
            record["hub"] = meta["hub"]
        if not preview:
            prepared[identity] = record
            save_journal(manifest, prepared)
    if preview:
        print(f"Preview only: {out}")
        return 0
    if prepare_only:
        return 0
    if snapshot is not None:
        _verify_current_facts(record, snapshot, now)
    if audit is not None:
        audit["generated"] = True
    receipts = publish_shared(NewsPost(identity, title, record["caption"], record["gw"], out,
                                       source="FPL VORTEX WC-FH", telegram_document=True),
                              journal, telegram, discord, now_iso=now.isoformat())
    if not delivery_complete(receipts):
        raise RuntimeError("Both WC-FH pitch delivery receipts are required")
    return 0


def _verify_current_facts(record, snapshot, now):
    facts = record.get("player_facts")
    deadline = record.get("checked_deadline")
    if not isinstance(facts, dict) or len(facts) != 15 or not isinstance(deadline, str):
        raise ValueError("Missing verified WC-FH draft input facts")
    event = next((e for e in snapshot.events if e.get("id") == record["gw"]), {})
    actual = datetime.fromisoformat(event.get("deadline_time", "").replace("Z", "+00:00"))
    if actual <= now or actual != datetime.fromisoformat(deadline.replace("Z", "+00:00")):
        raise ValueError("Official WC-FH draft deadline changed after preparation")
    fields = ("code", "team", "now_cost", "element_type", "status", "chance_of_playing_next_round")
    current = {str(p["id"]): p for p in snapshot.players if str(p["id"]) in facts}
    if current.keys() != facts.keys() or any(
            current[key].get(f) != original.get(f) for key, original in facts.items() for f in fields):
        raise ValueError("Official WC-FH player facts changed after preparation")


def prepared_current(record, image, now, expected_gameweek=None):
    """A recent, intact original pitch can be reused; no network or transport."""
    try:
        at = datetime.fromisoformat(record["prepared_at"])
        return (at.tzinfo is not None and timedelta(0) <= now-at <= MAX_PREPARED_AGE
                and (expected_gameweek is None or record["gw"] == expected_gameweek)
                and Path(image).is_file() and _digest(Path(image)) == record["sha256"])
    except (KeyError, TypeError, ValueError, OSError):
        return False


def needs_preparation(key, now, state_dir, assets):
    day = now.astimezone(TIMEZONE).date()
    identity = f"{day}:{key}"
    prior = load_journal(Path(state_dir)/"deliveries.json").get(identity, {})
    if any(prior.get(k) for k in ("delivered", "discord_delivered", "telegram_send_pending",
                                 "discord_send_pending", "telegram_photo_message_id")):
        return False
    record = load_journal(Path(state_dir)/"chip_pitch_prepared.json").get(identity, {})
    return not prepared_current(record, Path(assets)/f"{day}-{key}.png", now)


def prep_key(now, *, price_enabled=False):
    """Choose only the right Eastern occurrence despite paired UTC triggers."""
    local = now.astimezone(TIMEZONE)
    london = ZoneInfo("Europe/London")
    cutoff = datetime.combine(local.date() + timedelta(days=1), datetime.min.time(), london)
    warning = cutoff.astimezone(TIMEZONE) - timedelta(hours=1)
    from .fixture_dispatch import live_enabled
    for key, (_, _, weekday, hour, minute) in CHIP_SLOTS.items():
        if live_enabled(now):
            from .fixture_schedule import PREFERRED
            offset,hour,minute=PREFERRED[9 if key=="wildcard-pitch" else 10]
            weekday=(offset+1)%7
        target = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if price_enabled and abs(target-warning) < timedelta(minutes=45):
            target = max(target, warning+timedelta(minutes=45))
        lead = target-local
        # GitHub cron can arrive much later than its nominal start. On the
        # live fixture route, allow recovery on the same evening. The separate
        # sender still checks the actual official deadline and current roster.
        lower, upper = ((-45, 90) if live_enabled(now) else (25, 58))
        if weekday == local.weekday() and timedelta(minutes=lower) <= lead <= timedelta(minutes=upper):
            return key
    return None


def prepared_for(key, now, state_dir):
    row = load_journal(Path(state_dir) / "chip_pitch_prepared.json").get(
        f"{now.astimezone(TIMEZONE).date()}:{key}", {})
    return bool(row)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prep-key", action="store_true")
    mode.add_argument("--prepare", choices=CHIP_SLOTS)
    options = parser.parse_args()
    now = datetime.now(timezone.utc)
    key = prep_key(now, price_enabled=(ROOT / "vortex/daily_price_publisher.py").is_file())
    if options.prep_key:
        if key and needs_preparation(key, now, ROOT / "state", ROOT / "outbox" / "assets"):
            print(key)
        raise SystemExit(0)
    if options.prepare != key:
        raise SystemExit("Not a current WC-FH preparation window")
    from .fpl import collect_snapshot
    snap = collect_snapshot()
    raise SystemExit(publish(key, now, journal=ROOT / "state" / "deliveries.json",
                              assets=ROOT / "outbox" / "assets", telegram=None, discord=None,
                              expected_gameweek=snap.gameweek(), prepare_only=True,
                              clock=lambda: datetime.now(timezone.utc)))
