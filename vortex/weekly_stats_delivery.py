"""Prepare one immutable stats card and complete its configured delivery receipts."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from .delivery_policy import telegram_only, complete as delivery_complete, uncertain as delivery_uncertain, discord_transport, required_platforms
from . import weekly_stats
from .daily_stats_render import WEEKLY_SIZE, WEEKLY_MAX_BYTES, render_weekly_stats
from .graphic_numbers import updated_label
from .schedule import TIMEZONE
from .syndication import NewsPost, _caption_digest, load_journal, publish_shared, save_journal


def _image_digest(path):
    if path.stat().st_size > WEEKLY_MAX_BYTES:
        raise ValueError("Weekly Stats 8K PNG exceeds the shared attachment limit")
    with Image.open(path) as image:
        if (image.format != "PNG" or image.size != WEEKLY_SIZE
                or image.info.get("vortex_graphic_number") != updated_label("daily_stats")):
            raise ValueError("Weekly stats image is not the verified #2 PNG")
        image.verify()
    return sha256(path.read_bytes()).hexdigest()


def _delivered_history(manifest, receipts, key):
    names = sorted((name for name, record in manifest.items()
                    if name < key and record.get("state") == "prepared"
                    and (receipts.get(name, {}).get("delivered")
                         or receipts.get(name, {}).get("discord_delivered"))), reverse=True)
    return [manifest[name] for name in names[:4]]


def _verified_article(snapshot, now, gw, source, history):
    from .official_player_media import OfficialPlayerMedia

    loader = OfficialPlayerMedia()
    good = {}
    rejected = set()
    # There are at most 10 * 18 eligible player/metric pairs in the solver.
    # Each failed pass removes at least one distinct player/team pair.
    for _ in range(len(weekly_stats.METRICS) * 18 + 1):
        try:
            article, evidence = weekly_stats.build(snapshot, now, gw, source, history,
                                                   excluded_media=rejected)
        except ValueError as error:
            if rejected:
                raise ValueError("Ten eligible stories with real official portraits and club crests unavailable") from error
            raise
        before = len(rejected)
        for card in article.cards:
            pair = (card.photo_code, card.team_code)
            if pair not in good:
                result = loader.get(*pair)
                if result is None:
                    rejected.add(pair)
                else:
                    good[pair] = result
        if len(rejected) == before:
            return article, evidence, good
    raise ValueError("Weekly Stats official media search exceeded the eligibility pool")


def publish(*, snapshot, now, key, journal, manifest, assets, telegram, discord,
            preview=False, audit=None):
    date = now.astimezone(TIMEZONE).date().isoformat()
    path = assets / f"{date}-weekly-stats{'-preview' if preview else ''}.png"
    records = load_journal(manifest)
    deliveries = load_journal(journal)
    prior = deliveries.get(key, {})
    record = records.get(key) if not preview else None
    if record is None:
        if not preview and any(prior.get(field) for field in (
            "delivered", "discord_delivered", "telegram_send_pending", "discord_send_pending",
        )):
            raise RuntimeError("Original weekly stats evidence missing; refusing to replay different content")
        gw, _ = weekly_stats.recent_settled_round(snapshot, now)
        source = weekly_stats.fetch_round(gw)
        article, evidence, media = _verified_article(snapshot, now, gw, source,
                                                        _delivered_history(records, deliveries, key))
        if len(article.caption) > 1024:
            raise ValueError("Weekly stats caption exceeds Telegram's limit")
        assets.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=assets) as working:
            temporary = Path(working) / path.name
            render_weekly_stats(article, temporary, media)
            digest = _image_digest(temporary)
            temporary.replace(path)
        record = dict(evidence, state="prepared", caption=article.caption, image_sha256=digest)
        if not preview:
            records[key] = record
            save_journal(manifest, records)
    elif _image_digest(path) != record["image_sha256"]:
        raise ValueError("Original weekly #2 PNG changed; publication blocked")
    if preview:
        print(f"Weekly stats preview is local only: {path.name}")
        return 0

    if prior.get("caption_sha256") and prior["caption_sha256"] != _caption_digest(record["caption"]):
        raise ValueError("Original weekly #2 caption changed; publication blocked")
    if audit is not None:
        audit["generated"] = True
    post = NewsPost(identity=key, title=weekly_stats.TITLE, caption=record["caption"],
                    gameweek=record["source_gw"], image=path, source="Official FPL",
                    source_url=record["source_url"], telegram_document=True)
    receipts = publish_shared(post, journal, telegram, discord, send_discord=discord is not None,
                              now_iso=now.isoformat())
    if not receipts.get("delivered") or ((telegram_only() or discord is not None) and not delivery_complete(receipts)):
        raise RuntimeError("Weekly stats delivery requires the configured platform receipts")
    return 0
