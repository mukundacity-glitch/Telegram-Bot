"""One current branded BUY/HOLD comparison, delivered unchanged to either platform."""
from hashlib import sha256
from .delivery_policy import telegram_only, complete as delivery_complete, uncertain as delivery_uncertain, discord_transport, required_platforms
from .graphic_numbers import updated_label
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from .mini_league_model import KEY, build
from .publishing_window import assert_allowed
from .schedule import TIMEZONE, weekly_board_due
from .syndication import NewsPost, load_journal, publish_shared, save_journal


def publish(snapshot, now, *, journal, assets, telegram, discord, preview=False, audit=None,
            planner=build, renderer=None):
    if not preview:
        assert_allowed(now)
        if not weekly_board_due(KEY, now) or telegram is None or (discord is None and not telegram_only()):
            raise ValueError("Monday 07:00 Eastern and both destinations are required")
    day = now.astimezone(TIMEZONE).date()
    key = f"{day}:{KEY}"
    files = Path(assets)
    out = files / f"{day}-{KEY}{'-preview' if preview else ''}.png"
    manifest = Path(journal).with_name("mini_league_prepared.json")
    prepared = {} if preview else load_journal(manifest)
    record = prepared.get(key)
    if record:
        if not out.is_file() or record["sha256"] != sha256(out.read_bytes()).hexdigest():
            raise ValueError("Original #14 is missing or has changed; refuse replay")
        if snapshot.gameweek() != record["gw"]:
            raise ValueError("Prepared #14 belongs to a different gameweek")
    else:
        receipts = {} if preview else load_journal(journal)
        prior = receipts.get(key, {})
        if any(prior.get(k) for k in ("delivered", "discord_delivered", "telegram_send_pending", "discord_send_pending")):
            raise ValueError("Prior delivery needs its exact #14 preparation")
        plan = planner(snapshot, now)
        if not preview and any(r.get("gw") == plan["gameweek"] and receipts.get(k, {}).get("delivered")
                               for k, r in prepared.items()):
            print("No fresh next-gameweek BUY/HOLD comparison for this week")
            return 0
        if renderer is None:
            from .mini_league_graphic import render as renderer
        files.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=files) as tmp:
            path = Path(tmp) / out.name
            renderer(plan, path)
            with Image.open(path) as im:
                if im.size != (7680, 4320) or im.format != "PNG" or im.info.get("vortex_graphic_number") != updated_label("mini-league-buy-hold"):
                    raise ValueError("The original #14 8K board was not verified")
                im.verify()
            if path.stat().st_size > 10_000_000 or len(plan["caption"]) > 1024:
                raise ValueError("Original 8K image or caption exceeds the shared delivery limit")
            digest = sha256(path.read_bytes()).hexdigest()
            path.replace(out)
        record = {"sha256": digest, "gw": plan["gameweek"], "caption": plan["caption"]}
        if not preview:
            prepared[key] = record
            save_journal(manifest, prepared)
    if preview:
        print(f"Local-only: {out}")
        return 0
    if audit is not None:
        audit["generated"] = True
    receipts = publish_shared(NewsPost(key, "Mini-League Edge: Buy vs Hold", record["caption"],
                                       record["gw"], out, source="Official FPL", telegram_document=True),
                              journal, telegram, discord, now_iso=now.isoformat())
    if not delivery_complete(receipts):
        raise RuntimeError("The #14 comparison requires both platform receipts")
    return 0
