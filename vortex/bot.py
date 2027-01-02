"""Entry point for cron dispatch, Telegram delivery, and durable-state writes."""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo
from typing import Any

from .delivery_policy import telegram_only, complete as delivery_complete, uncertain as delivery_uncertain, discord_transport, required_platforms
from .content import generate
from .fpl import collect_snapshot, price_snapshot, upcoming_deadline
from .render import render
from .schedule import CHIP_SLOTS, MINI_LEAGUE, NOTEBOOK_SLOTS, POSITION_WATCH, REFRESHED_WEEKLY, WEEKLY_DUAL_BOARDS, resolve_slot
from .telegram import TelegramClient
from .telegram_spacing import DeliveryDeferred
from .syndication import DiscordWebhookClient, NewsPost, publish_shared
from .editorial_dedup import check_revision, revision_record

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "state"
OUTPUT = ROOT / "output"


def read_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise RuntimeError(f"Cannot safely read prior state at {path.name}") from error
    if not isinstance(parsed, dict):
        raise RuntimeError(f"Invalid state format for {path.name}")
    return parsed


def write_state(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    temp.replace(path)


def _publish_sunday_fdr(*, key, snapshot, now, journal, prior, client,
                        dual_publish, preview_only, audit):
    """Publish the pinned FDR image itself, using the original #1 receipt key."""
    from .sunday_fdr import TITLE, caption_from_png, generate as generate_fdr

    day = now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    # Keep the exact PNG and its embedded caption across GitHub runner retries.
    # The standard publisher checkpoints outbox/assets/*.png with its receipts.
    assets = OUTPUT if preview_only else ROOT / "outbox" / "assets"
    name = f"{day}-sunday-fdr{'-preview' if preview_only else ''}.png"
    path = assets / name
    if path.is_file() and not preview_only:
        caption = caption_from_png(path)
    else:
        if not preview_only and any(prior.get(field) for field in (
            "delivered", "discord_delivered", "telegram_send_pending", "discord_send_pending",
        )):
            raise RuntimeError("Original All Competitions FDR image missing; refusing to replay different media")
        assets.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=assets) as tmp:
            candidate = Path(tmp) / name
            caption = generate_fdr(candidate, preview=preview_only)
            if caption != caption_from_png(candidate):
                raise RuntimeError("All Competitions FDR caption does not match the saved image")
            candidate.replace(path)

    if not isinstance(caption, str) or not caption.strip() or len(caption) > 1024:
        raise ValueError("All Competitions FDR requires a complete Telegram-length caption")
    if preview_only:
        print(f"All Competitions FDR preview generated locally: {path.name}")
        return 0
    gw = (snapshot or collect_snapshot()).gameweek()
    if type(gw) is not int or gw <= 0:
        raise RuntimeError("No official gameweek available for All Competitions FDR")
    if audit is not None:
        audit["generated"] = True
    post = NewsPost(identity=key, title=TITLE, caption=caption,
                    gameweek=gw, image=path, source="Official FPL", telegram_document=True)
    receipts = publish_shared(post, journal, client, discord_transport(DiscordWebhookClient) if dual_publish else None,
                              send_discord=dual_publish, now_iso=now.isoformat())
    if not receipts.get("delivered") or (dual_publish and not delivery_complete(receipts)):
        raise RuntimeError("All Competitions FDR delivery requires all configured platform receipts")
    print(f"SHARED DELIVERY {key}: Telegram={bool(receipts.get('delivered'))}, "
          f"Discord={bool(receipts.get('discord_delivered'))}")
    return 0


def _position_watch_cutover_status(day):
    """Guard a same-day rollout against old #3 receipts; never clear them."""
    prefix = f"{day}:task1:{POSITION_WATCH}:GW"
    existing = tuple(row for key, row in read_state(STATE / "autonomous_editions.json").items()
                     if key.startswith(prefix))
    if not existing:
        return None
    journal = read_state(STATE / "chatgpt_deliveries.json")
    pending = ("telegram_send_pending", "telegram_album_pending", "discord_send_pending",
               "discord_album_pending")
    sent = ("delivered", "discord_delivered")
    previous = [receipt for row in existing if (identity := row.get("identity"))
                for key, receipt in journal.items() if key.startswith(f"{identity}:page")]
    if any(receipt.get(flag) for receipt in previous for flag in pending):
        return "uncertain"
    if (any(row.get("status") in ("delivered", "already-delivered") for row in existing)
            or any(receipt.get(flag) for receipt in previous for flag in sent)):
        return "delivered"
    return None


def run(requested: str, scheduled_cron: str | None = None, *, snapshot=None, now=None, audit=None) -> int:
    explicit_now = now is not None
    now = now or datetime.now(timezone.utc)
    # The GitHub "Run workflow" button is NOT how to turn on cron.
    # A manual AUTO selection must never send a test message or
    # accidentally post a duplicate at the wrong time.
    if requested == "auto" and not scheduled_cron:
        print("AUTO SCHEDULING CONFIGURED: no manual post. GitHub's scheduled "
              "cron events publish the appropriate slot automatically.")
        return 0
    slot = resolve_slot(requested, scheduled_cron, now)
    from .graphic_numbers import refreshed_only, UPDATED_POSTS
    if refreshed_only() and slot not in UPDATED_POSTS and not slot.startswith("preview"):
        raise ValueError("Retired or unnumbered post cannot be published")
    offline_preview = slot.startswith("preview-") and slot.removeprefix("preview-") in WEEKLY_DUAL_BOARDS
    client = None if offline_preview or slot in (POSITION_WATCH, MINI_LEAGUE) or slot in NOTEBOOK_SLOTS or slot in CHIP_SLOTS or slot in REFRESHED_WEEKLY else TelegramClient()
    if slot == "discover":
        connected_username = client.get_bot_username()
        print(f"GitHub secret connects to Telegram bot: @{connected_username}")
        if connected_username.casefold() != "fplvortexdailybot":
            print("WRONG BOT TOKEN: TELEGRAM_BOT_TOKEN does not belong to @FPLVortexDailyBot.", file=sys.stderr)
            return 1
        chats = client.discover_chats()
        for item in chats:
            print(f"Telegram chat: {item['title']} ({item['type']}) => chat id {item['id']}")
        if not chats:
            print("No pending chat messages found for @FPLVortexDailyBot. Send a NEW message such as 'hello' to the bot, then immediately run discover again. Check that another service is not polling the same bot.")
        return 0
    if slot == "test":
        client.send_text("🦁 FPL VORTEX Telegram delivery test ✅\nNo scheduled graphics have been activated by this test.")
        print("Telegram test delivered successfully")
        return 0

    preview_only = slot == "preview" or slot.startswith("preview-")
    dual_publish = not preview_only and (slot in (POSITION_WATCH, MINI_LEAGUE) or slot in NOTEBOOK_SLOTS or slot in CHIP_SLOTS or slot in REFRESHED_WEEKLY
                                       or os.getenv("DUAL_PUBLISH_ENABLED", "false").lower() == "true")
    if dual_publish:
        from .delivery_preflight import assert_dual_destinations
        try:
            assert_dual_destinations()
        except RuntimeError:
            if slot in WEEKLY_DUAL_BOARDS:
                report = CHIP_SLOTS[slot][1] if slot in CHIP_SLOTS else NOTEBOOK_SLOTS[slot].title if slot in NOTEBOOK_SLOTS else {"elite": "All Competitions FDR", "daily_stats": "Monday weekly stats",
                          POSITION_WATCH: "Position Watch", MINI_LEAGUE: "Mini-League Edge"}.get(slot, slot)
                message = f"{report} requires verified Telegram and Discord destinations"
                if audit is not None:
                    audit["error"] = message
                print(f"Delivery failed: {message}", file=sys.stderr)
                return 1
            # Preserve the PRE-EXISTING working Telegram schedule if the
            # Telegram repository lacks its own Discord webhook secret.
            # New migrated tasks still fail closed without both destinations.
            print("Discord credential not configured here; retaining legacy Telegram delivery")
            dual_publish = False
            # Telegram-only runs still require the real blue master, authentic
            # player/club imagery, and semantic cross-day duplicate checks.
            # Missing Discord credentials must NOT disable Telegram QA.
    publication_slot = "comparison" if slot == "preview" else slot.removeprefix("preview-") if preview_only else slot
    daily_board = publication_slot in WEEKLY_DUAL_BOARDS
    dated_run = audit is not None and bool(scheduled_cron) and not preview_only
    delivery_state_path = STATE / "deliveries.json"
    price_state_path = STATE / "prices.json"
    delivery_state = read_state(delivery_state_path)
    editorial_path = STATE / "editorial_versions.json"
    editorial = read_state(editorial_path)
    day = now.astimezone(ZoneInfo("America/New_York")).date()
    key = f"{day}:{publication_slot if publication_slot == POSITION_WATCH else slot}"
    if (scheduled_cron or daily_board) and not preview_only and slot != "projections" and delivery_state.get(key, {}).get("delivered") and (
        not dual_publish or delivery_complete(delivery_state.get(key, {}))
    ):
        print(f"ALREADY DELIVERED {key}; skipping duplicate")
        return 0

    try:
        if publication_slot in REFRESHED_WEEKLY:
            from .wednesday_delivery import publish
            official = snapshot or collect_snapshot()
            checked_at = now if explicit_now else datetime.now(timezone.utc)
            return publish(publication_slot, official, checked_at, journal=delivery_state_path,
                           assets=OUTPUT if preview_only else ROOT / "outbox" / "assets",
                           telegram=None if preview_only else TelegramClient(),
                           discord=discord_transport(DiscordWebhookClient) if dual_publish else None,
                           preview=preview_only, audit=audit)
        if publication_slot == MINI_LEAGUE:
            from .mini_league_delivery import publish
            official = snapshot or collect_snapshot()
            checked_at = now if explicit_now else datetime.now(timezone.utc)
            return publish(official, checked_at, journal=delivery_state_path,
                           assets=OUTPUT if preview_only else ROOT / "outbox" / "assets",
                           telegram=None if preview_only else TelegramClient(),
                           discord=discord_transport(DiscordWebhookClient) if dual_publish else None,
                           preview=preview_only, audit=audit)
        if publication_slot in CHIP_SLOTS:
            from .chip_pitch_delivery import publish
            official = snapshot or collect_snapshot()
            return publish(publication_slot, now, journal=delivery_state_path,
                           assets=OUTPUT if preview_only else ROOT / "outbox" / "assets",
                           telegram=None if preview_only else TelegramClient(),
                           discord=discord_transport(DiscordWebhookClient) if dual_publish else None,
                           expected_gameweek=official.gameweek(), preview=preview_only, audit=audit, snapshot=official)
        if publication_slot in NOTEBOOK_SLOTS:
            from .notebook_delivery import publish
            return publish(publication_slot, now, journal=delivery_state_path,
                           assets=OUTPUT if preview_only else ROOT / "outbox" / "assets",
                           telegram=None if preview_only else TelegramClient(),
                           discord=discord_transport(DiscordWebhookClient) if dual_publish else None,
                           preview=preview_only, audit=audit)
        if publication_slot == "elite":
            return _publish_sunday_fdr(
                key=key, snapshot=snapshot, now=now, journal=delivery_state_path,
                prior=delivery_state.get(key, {}), client=client, dual_publish=dual_publish,
                preview_only=preview_only, audit=audit,
            )
        if publication_slot == "daily_stats":
            from .weekly_stats_delivery import publish
            return publish(
                snapshot=snapshot or collect_snapshot(), now=now, key=key, journal=delivery_state_path,
                manifest=STATE / "weekly_stats.json",
                assets=OUTPUT if preview_only else ROOT / "outbox" / "assets",
                telegram=client, discord=discord_transport(DiscordWebhookClient) if dual_publish else None,
                preview=preview_only, audit=audit,
            )
        if publication_slot == POSITION_WATCH:
            if not preview_only:
                from .publishing_window import assert_allowed
                assert_allowed(now)
                prior = _position_watch_cutover_status(day)
                if prior == "uncertain":
                    raise RuntimeError("Reconcile the former Position Watch upload before sending #3")
                if prior == "delivered":
                    print(f"ALREADY DELIVERED {key} by the former route; skipping duplicate")
                    return 0
            from .sunday_position_delivery import publish
            return publish(
                snapshot=snapshot or collect_snapshot(), now=now, key=key, journal=delivery_state_path,
                assets=OUTPUT if preview_only else ROOT / "outbox" / "assets",
                telegram=None if preview_only else TelegramClient(),
                discord=discord_transport(DiscordWebhookClient) if dual_publish else None,
                preview=preview_only, audit=audit,
            )
        snapshot = snapshot or collect_snapshot()
        previous_prices = read_state(price_state_path)
        article = generate(publication_slot, snapshot, now, previous_prices)
        if publication_slot == "prices" and not preview_only and not any(
            card.team_code is not None for card in article.cards
        ):
            if not isinstance(previous_prices.get("prices"), dict):
                write_state(price_state_path, price_snapshot(snapshot))
            print("NO CONFIRMED PRICE MOVES; skipping publication")
            return 0
        projection_history_path = STATE / "projection_history.json"
        projection_history = {}
        if publication_slot == "projections":
            from .projection_trends import compare, require_publishable
            # Do not render or acknowledge an all-unverified FDR-only board.
            require_publishable(article)
            projection_history = read_state(projection_history_path)
            article, major_moves = compare(article, projection_history, now)
            print(f"PROJECTION QA: sufficient verified data; {major_moves} major moves")
        if (not preview_only
            and os.getenv("FPL_PORTED_TASKS_ENABLED", "false").lower() == "true"
            and dual_publish):
            from .ported_topic_guard import previously_posted_same_players
            recorded = read_state(STATE / "ported_task_versions.json")
            if previously_posted_same_players(publication_slot, article, recorded, now):
                print(f"ALREADY COVERED TODAY {publication_slot}: official player/topic overlap; skip duplicate")
                return 0
        if publication_slot == "review":
            # Keep the existing daily receipt identity; monitor is now forward-looking.
            deadline = upcoming_deadline(snapshot)
            if deadline is None or deadline <= datetime.now(timezone.utc):
                raise RuntimeError("Next-GW monitor deadline has passed or is unavailable")
        if publication_slot in ("buy", "sell", "projections", "team_analysis", "transfer_suggestions", "midfielders", "start_bench"):
            deadline = upcoming_deadline(snapshot)
            # Use the same API snapshot for both the heading and the deadline.
            # A delayed scheduled job must never publish a locked GW.
            if deadline is None or deadline <= datetime.now(timezone.utc):
                raise RuntimeError("Next-GW recommendation deadline has passed or is unavailable")
            # Existing slots retain their original dedup keys and publish behavior.
            key += f":GW{article.gw}"
            if scheduled_cron and not preview_only and delivery_state.get(key, {}).get("delivered") and (
                not dual_publish or delivery_complete(delivery_state.get(key, {}))
            ):
                if publication_slot != "projections":
                    print(f"ALREADY DELIVERED {key}; skipping duplicate")
                    return 0
                # Old release delivered an unsourced FDR-only graphic.
                # Permit exactly one sourced correction, but never a second
                # successful full-coverage report on the same Eastern day.
                from .publication_rules import publication_group, semantic_fingerprint
                from math import ceil
                prior = editorial.get(publication_group(article), {})
                rows = (prior.get("evidence") or {}).get("fixtures") or []
                valid_previous = sum(
                    all(row.get(k) is not None for k in
                        ("home_goals", "away_goals", "home_cs", "away_cs"))
                    for row in rows
                )
                if not (prior.get("confirmed") and rows
                        and valid_previous < ceil(0.8 * len(rows))):
                    print(f"ALREADY DELIVERED {key}; one valid daily board already sent")
                    return 0
                key += f":corrected:{semantic_fingerprint(article)[:12]}"
        # Daily boards use the Eastern date and original slot receipt as the
        # publication identity, including on days when the feed is unchanged.
        if not (preview_only or daily_board or dated_run) and os.getenv("FPL_SEMANTIC_DEDUP_ENABLED", "false").lower() == "true":
            group, article, key, version, evidence, already_posted = check_revision(
                editorial, article, delivery_state, key, dual_publish)
            if already_posted:
                print(f"UNCHANGED TOPIC {group}; skipped repeated publication")
                return 0
            editorial[group] = revision_record(
                group, key, version, evidence, delivery_state.get(key, {}),
                dual_publish, now.isoformat())
            # Write the new version only AFTER rendering and delivery.
            # A missing crest must not leave a permanent pending revision.
        else:
            group = None

        path = OUTPUT / f"FPLVortex_GW{article.gw}_{slot}.png"
        if audit is not None:
            from .queue_retry import dated_caption, verified_caption
            caption = verified_caption(article.title, article.caption)
            if dated_run:
                caption = dated_caption(caption, now.astimezone(ZoneInfo("America/New_York")).date())
        else:
            caption = article.caption
        if os.getenv("FPL_ENRICHED_VISUALS_ENABLED", "false").lower() == "true":
            from .publish_checks import render_checked, validate_article
            if audit is not None:
                validate_article(article, snapshot)
            try:
                render_checked(article, snapshot, path)
            except (RuntimeError, OSError) as exc:
                # Only a validated caption with a concrete fact and takeaway
                # can stand alone if the image asset or renderer fails.
                if audit is None or publication_slot == "projections":
                    raise
                from .queue_retry import failure_reason
                audit["image_error"] = failure_reason(exc)
                print(f"{publication_slot} image fallback: {audit['image_error']}")
                path = None
        else:
            render(article, path)
        from .graphic_numbers import CATALOG, stamp
        if path is not None and (publication_slot in CATALOG or scheduled_cron):
            stamp(path, publication_slot, required=bool(scheduled_cron))
        if audit is not None:
            audit["generated"] = True
        if publication_slot in ("buy", "sell", "review", "projections", "team_analysis", "transfer_suggestions", "midfielders", "start_bench"):
            # Rendering can run across a deadline; abort before external delivery.
            if datetime.now(timezone.utc) >= deadline:
                raise RuntimeError("GW deadline elapsed during recommendation generation")
        if not preview_only and audit is not None:
            from .daily_cutover import reserve_legacy_article
            reserve_legacy_article(article, snapshot, now, key, STATE / "cutover_featured_players.json")
        if dual_publish or ((daily_board or audit is not None) and not preview_only):
            # One canonical image/caption, two independent durable receipts.
            # An existing Telegram delivery is never resent solely because
            # Discord failed or was enabled later.
            post = NewsPost(identity=key, title=article.title, caption=caption,
                            gameweek=article.gw, image=path, source="Official FPL")
            try:
                receipts = publish_shared(post, delivery_state_path, client,
                                          discord_transport(DiscordWebhookClient) if dual_publish else None,
                                          send_discord=dual_publish, now_iso=now.isoformat())
            finally:
                # publish_shared checkpoints each platform even on a partial
                # error. Persist editorial recovery mapping for the next run.
                if group is not None:
                    latest_receipt = read_state(delivery_state_path).get(key, {})
                    editorial[group] = revision_record(
                        group, key, version, evidence, latest_receipt,
                        True, now.isoformat())
                    write_state(editorial_path, editorial)
            message_id = receipts.get("telegram_message_id")
            print(f"SHARED DELIVERY {key}: Telegram={bool(receipts.get('delivered'))}, "
                  f"Discord={bool(receipts.get('discord_delivered'))}")
        else:
            send = client.send_shared_png if daily_board else client.send_png
            message_id = send(path, article.caption, article.title + (" — PREVIEW" if preview_only else ""), article.gw)
            if preview_only:
                print(f"PREVIEW DELIVERED with Telegram message {message_id}; normal daily delivery state unchanged")
                return 0
            delivery_state[key] = {"delivered": True, "telegram_message_id": message_id, "timestamp": now.isoformat(), "gameweek": article.gw}
            if len(delivery_state) > 150:
                keys = sorted(delivery_state.keys())[-120:]
                delivery_state = {old_key: delivery_state[old_key] for old_key in keys}
            write_state(delivery_state_path, delivery_state)
            if group is not None:
                editorial[group] = revision_record(
                    group, key, version, evidence, delivery_state[key],
                    False, now.isoformat())
                write_state(editorial_path, editorial)
        if slot == "prices":
            write_state(price_state_path, price_snapshot(snapshot))
        if publication_slot == "projections" and not preview_only:
            from .projection_trends import record
            write_state(projection_history_path, record(article, projection_history, now))
        print(f"DELIVERED {key} with message {message_id} and {article.gw=} ({path.name if path else 'text'})")
        return 0
    except DeliveryDeferred:
        raise
    except Exception as error:
        safe_type = type(error).__name__
        safe_message = str(error).replace(os.environ.get("TELEGRAM_BOT_TOKEN", ""), "[REDACTED]") if os.environ.get("TELEGRAM_BOT_TOKEN") else str(error)
        if audit is not None:
            from .queue_retry import failure_reason
            audit["error"] = failure_reason(error)
        print(f"Delivery failed: {audit['error'] if audit is not None else f'{safe_type}: {safe_message[:300]}'}", file=sys.stderr)
        # GitHub Actions records failed runs; do not spam the audience with retry alerts.
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="FPL Vortex Telegram content delivery")
    parser.add_argument("--slot", default="auto", choices=["auto", "discover", "test", "elite", "comparison", "preview", "prices", "transfer", "captaincy", "review", "evening", "preview-transfer", "preview-prices", "preview-captaincy", "preview-review", "preview-elite", "preview-evening", "buy", "sell", "preview-buy", "preview-sell", "projections", "team_analysis", "transfer_suggestions", "preview-projections", "daily_stats", "preview-daily_stats", "preview-team_analysis", "preview-transfer_suggestions", "midfielders", "preview-midfielders", "start_bench", "preview-start_bench", f"preview-{POSITION_WATCH}", f"preview-{MINI_LEAGUE}", *(f"preview-{key}" for key in (*NOTEBOOK_SLOTS, *CHIP_SLOTS)), *(f"preview-{key}" for key in REFRESHED_WEEKLY)])
    args = parser.parse_args()
    return run(args.slot, os.environ.get("SCHEDULED_CRON"))


if __name__ == "__main__":
    raise SystemExit(main())
