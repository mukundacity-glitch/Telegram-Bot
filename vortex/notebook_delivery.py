"""Publish one verified, frozen notebook PNG through the existing two-platform publisher."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from .delivery_policy import telegram_only, complete as delivery_complete, uncertain as delivery_uncertain, discord_transport, required_platforms
from .notebook_slots import BY_KEY, ET
from .publishing_window import assert_allowed
from .syndication import NewsPost, load_journal, publish_shared, save_journal

NATIVE_PORTRAIT = (4320, 7680)


def _sha(path):
    with path.open("rb") as f:
        digest = sha256()
        for block in iter(lambda: f.read(512 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _validate_png(path, label):
    with Image.open(path) as image:
        if (image.format != "PNG" or image.size != NATIVE_PORTRAIT
                or image.info.get("vortex_graphic_number") != label):
            raise ValueError("Notebook output must be a native 8K PNG with the registered post number")
        image.verify()


def publish(key, now, *, journal, assets, telegram, discord, preview=False, audit=None, generator=None):
    from .graphic_numbers import updated_label

    slot = BY_KEY[key]
    day = now.astimezone(ET).date()
    identity = f"{day}:{key}"
    label = updated_label(key)
    if not preview:
        assert_allowed(now)
        from .fixture_dispatch import active_for
        if not (slot.due(now) or active_for(key,now)):
            raise ValueError("Notebook edition is outside its Eastern publication day or before its start time")
        if telegram is None or (discord is None and not telegram_only()):
            raise ValueError("Notebook editions require both Telegram and Discord destinations")
    assets = Path(assets)
    target = assets / f"{day}-{key}{'-preview' if preview else ''}.png"
    manifest = Path(journal).with_name("notebook_editions.json")
    prepared = {} if preview else load_journal(manifest)
    previous = prepared.get(identity)
    if previous:
        if _sha(target) != previous.get("sha256"):
            raise ValueError("Notebook PNG changed after preparation; refuse unsafe retry")
        _validate_png(target, label)
        gw, caption = previous["gw"], previous["caption"]
    else:
        prior = {} if preview else load_journal(journal).get(identity, {})
        if any(prior.get(f) for f in ("delivered", "discord_delivered",
                                      "telegram_send_pending", "discord_send_pending")):
            raise ValueError("Original notebook output is required before reconciling the delivery")
        if generator is None:
            from .notebook_reports import render
            def generator(report, target_dir, label):
                return render(report, target_dir, label, goal_archive=None if preview else
                              Path(journal).with_name("notebook_goal_events.json"))
        assets.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="notebook-", dir=assets) as tmp:
            image, notebook_caption, meta = generator(slot.report, Path(tmp), label)
            _validate_png(Path(image), label)
            gw = meta.get("gameweek")
            if type(gw) is not int or not 1 <= gw <= 38 or not notebook_caption.strip():
                raise ValueError("Notebook output has no current gameweek or caption")
            # Date and label distinguish legitimate new weekly issues from a repeated send.
            caption = f"{label} • {slot.title} • {day.strftime('%d %b %Y')}\n\n{notebook_caption.strip()}"
            if len(caption) > 1024:
                raise ValueError("Notebook caption is too long for Telegram")
            Path(image).replace(target)
        if not preview:
            prepared[identity] = {"sha256": _sha(target), "caption": caption, "gw": gw,
                                  "image": target.name, "report": slot.report, "number": label}
            save_journal(manifest, prepared)
    if preview:
        print(f"Local-only notebook PNG: {target}")
        return 0
    if audit is not None:
        audit["generated"] = True
    receipts = publish_shared(NewsPost(identity, slot.title, caption, gw, target,
                                       source="FPL VORTEX approved analytics notebook",
                                       telegram_document=True),
                              journal, telegram, discord, now_iso=now.isoformat())
    if not delivery_complete(receipts):
        raise RuntimeError("Both notebook platform delivery receipts are required")
    return 0
