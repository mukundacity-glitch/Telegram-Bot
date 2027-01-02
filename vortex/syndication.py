"""Shared Telegram/Discord delivery with independent, durable receipts.

No network calls occur unless a caller explicitly enables the shared publisher.
Existing Telegram HTML/photo rendering is delegated to TelegramClient.
"""
from __future__ import annotations

import json
import os
import time
import fcntl
import hashlib
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import requests

from .delivery_policy import telegram_only, complete as delivery_complete, uncertain as delivery_uncertain, discord_transport, required_platforms
from .x_mirror_export import export_confirmed


class DeliveryUncertain(RuntimeError):
    """An external platform may have accepted a send without a receipt."""


class DeliveryRejected(RuntimeError):
    """Confirmed rejection: no message was accepted; retry is safe."""


@dataclass(frozen=True)
class NewsPost:
    identity: str
    title: str
    caption: str
    gameweek: int
    image: Path | None = None
    source: str = ""
    source_url: str = ""
    player_name: str = ""
    team_name: str = ""
    photo_code: int | None = None
    club_code: int | None = None
    telegram_document: bool = False
    telegram_copy: str | None = None


def load_journal(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError("Cannot read delivery journal; refusing unsafe replay") from exc
    if not isinstance(raw, dict) or any(not isinstance(v, dict) for v in raw.values()):
        raise RuntimeError("Invalid delivery journal; refusing unsafe replay")
    return raw


def save_journal(path: Path, state: dict[str, dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(state, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
                         encoding="utf-8")
    os.replace(temporary, path)


class DiscordWebhookClient:
    """Wait for a Discord message receipt. Never include webhook URLs in errors."""

    def __init__(self, webhook_url: str | None = None, session: requests.Session | None = None,
                 sleeper=time.sleep):
        self.url = webhook_url if webhook_url is not None else os.environ.get("DISCORD_WEBHOOK_URL", "")
        if not self.url or urlsplit(self.url).scheme != "https" or urlsplit(self.url).hostname not in {
            "discord.com", "discordapp.com", "canary.discord.com", "ptb.discord.com"
        } or not urlsplit(self.url).path.startswith("/api/webhooks/"):
            raise ValueError("DISCORD_WEBHOOK_URL must be a configured Discord webhook secret")
        self.session = session or requests.Session()
        self.sleep = sleeper

    def _send(self, payload: dict[str, Any], file: Path | None) -> str:
        for attempt in range(3):
            try:
                args: dict[str, Any] = {
                    "params": {"wait": "true"}, "timeout": 35,
                }
                if file:
                    with file.open("rb") as stream:
                        response = self.session.post(
                            self.url, data={"payload_json": json.dumps(payload)},
                            files={"files[0]": (file.name, stream, "image/png")}, **args)
                else:
                    response = self.session.post(self.url, json=payload, **args)
                if response.status_code == 429:
                    delay = response.headers.get("Retry-After", "1")
                    try:
                        retry_seconds = min(10.0, max(0.5, float(delay)))
                    except ValueError:
                        retry_seconds = 2.0
                    if attempt < 2:
                        self.sleep(retry_seconds)
                        continue
                elif 500 <= response.status_code <= 599:
                    # 5xx is not proof that Discord failed to accept a message.
                    raise DeliveryUncertain("Discord acceptance unknown after server error")
                if not 200 <= response.status_code < 300:
                    raise DeliveryRejected("Discord confirmed delivery rejection")
                try:
                    receipt = response.json()
                except ValueError:
                    raise DeliveryUncertain("Discord message receipt could not be decoded") from None
                if not isinstance(receipt, dict) or not receipt.get("id"):
                    raise DeliveryUncertain("Discord did not return a confirmed message ID")
                return str(receipt["id"])
            except requests.RequestException:
                # Never resubmit a possibly accepted webhook after a timeout.
                raise DeliveryUncertain("Discord delivery network outcome unknown") from None
        raise RuntimeError("Discord rate limit persisted after bounded retries")

    def send(self, post: NewsPost) -> str:
        from .publishing_window import assert_allowed
        assert_allowed()
        content = post.caption
        if len(content) > 2000:
            raise ValueError("Discord content exceeds 2000 characters; no silent truncation")
        payload = {"username": "FPL VORTEX", "content": content,
                   "allowed_mentions": {"parse": []}}
        if post.image and (not post.image.is_file() or post.image.stat().st_size < 500):
            raise ValueError("Shared image missing or invalid")
        return self._send(payload, post.image)

    def edit_news(self, message_id: str, post: NewsPost) -> str:
        """Replace the same webhook-owned message's media, never send a duplicate."""
        from .publishing_window import assert_allowed
        assert_allowed()
        if not str(message_id).isdigit() or not post.image or not post.image.is_file():
            raise ValueError("Discord edit requires original receipt and verified image")
        if len(post.caption) > 2000:
            raise ValueError("Discord content exceeds 2000 characters")
        url = self.url.split("?", 1)[0].rstrip("/") + "/messages/" + str(message_id)
        payload = {"content": post.caption, "allowed_mentions": {"parse": []},
                   "attachments": [{"id": 0, "filename": post.image.name}]}
        try:
            with post.image.open("rb") as stream:
                response = self.session.patch(url, data={"payload_json": json.dumps(payload)},
                    files={"files[0]": (post.image.name, stream, "image/png")}, timeout=35)
            if not 200 <= response.status_code < 300:
                raise DeliveryRejected("Discord edit rejected")
            if str(response.json().get("id")) != str(message_id):
                raise DeliveryUncertain("Discord edit receipt mismatch")
        except (requests.RequestException, ValueError):
            raise DeliveryUncertain("Discord edit outcome unconfirmed") from None
        return str(message_id)

    def send_album(self, images, caption):
        from contextlib import ExitStack
        from .publishing_window import assert_allowed
        assert_allowed()
        payload={'username':'FPL VORTEX','content':caption,'allowed_mentions':{'parse':[]}}
        try:
            with ExitStack() as stack:
                files=[(f'files[{i}]',(path.name,stack.enter_context(path.open('rb')),'image/png')) for i,path in enumerate(images)]
                response=self.session.post(self.url,params={'wait':'true'},timeout=60,
                                           data={'payload_json':json.dumps(payload)},files=files)
            if 400<=response.status_code<500:raise DeliveryRejected('Discord rejected album delivery')
            if not 200<=response.status_code<300:raise RuntimeError('Discord album acceptance is uncertain')
            receipt=response.json()
            if not receipt.get('id') or len(receipt.get('attachments',[]))!=len(images):
                raise RuntimeError('Discord album did not confirm every attachment')
            return str(receipt['id'])
        except (requests.RequestException,ValueError):
            raise RuntimeError('Discord album network/JSON failure; receipt not confirmed') from None


@contextmanager
def _receipt_lock(path: Path):
    """Lock journal readers/writers on the same runner, without changing jobs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".delivery.lock")
    with lock_path.open("a+b") as gate:
        fcntl.flock(gate.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(gate.fileno(), fcntl.LOCK_UN)


def _caption_digest(caption: str) -> str:
    return hashlib.sha256(" ".join(caption.split()).casefold().encode("utf-8")).hexdigest()


def record_telegram_receipt(entry, message_id, *, delivered_at=None, verification_source="telegram-bot-api"):
    if type(message_id) is not int or message_id <= 0:
        raise DeliveryUncertain("Telegram response did not confirm a positive message ID")
    entry.update(delivered=True, telegram_message_id=message_id,
                 telegram_delivered_at=delivered_at or datetime.now(timezone.utc).isoformat(),
                 telegram_verification_source=verification_source)
    for field in ("telegram_send_pending", "telegram_album_pending",
                  "telegram_uncertain_at", "telegram_verification_required"):
        entry.pop(field, None)


def publish_shared(post: NewsPost, journal_path: Path, telegram: Any,
                   discord: DiscordWebhookClient | Any,
                   *, send_telegram: bool = True, send_discord: bool = True,
                   now_iso: str = "") -> dict[str, Any]:
    with _receipt_lock(journal_path):
        return _publish_shared_locked(post, journal_path, telegram, discord,
                                      send_telegram=send_telegram,
                                      send_discord=send_discord, now_iso=now_iso)


def _publish_shared_locked(post: NewsPost, journal_path: Path, telegram: Any,
                           discord: DiscordWebhookClient | Any,
                           *, send_telegram: bool = True, send_discord: bool = True,
                           now_iso: str = "") -> dict[str, Any]:
    """Checkpoint platform receipts; fence uncertain Telegram uploads.

    A Telegram read timeout does not prove a missing message. The persisted
    telegram_send_pending fence prevents a duplicate on later scheduled runs.
    Confirmed 4xx rejections and ordinary stub failures remain retryable.
    """
    if not post.identity or not post.caption.strip():
        raise ValueError("Missing immutable identity or content")
    journal = load_journal(journal_path)
    entry = dict(journal.get(post.identity, {}))
    digest = _caption_digest(post.caption)
    original_digest = entry.get("caption_sha256")
    alias_partial_telegram = False
    # A semantic version change or another runner route cannot make an exact
    # same-caption delivery new. Copy only CONFIRMED per-platform receipts.
    for prior_id, prior in journal.items():
        if prior_id == post.identity or not isinstance(prior, dict):
            continue
        if prior.get("caption_sha256") != digest:
            continue
        # A verified daily price edition is new on a different official date
        # even when its change counts and manager copy happen to be identical.
        # Keep same-day aliases and all other semantic duplicate fences.
        price_prefix = "daily-price-confirmed-"
        if post.identity.startswith(price_prefix) and prior_id.startswith(price_prefix):
            current_day = post.identity[len(price_prefix):len(price_prefix)+8]
            prior_day = prior_id[len(price_prefix):len(price_prefix)+8]
            if current_day.isdigit() and prior_day.isdigit() and current_day != prior_day:
                continue
        # Rotation's date is the immutable Wednesday identity of a weekly
        # report, not the physical retry day. A new cycle is a new edition.
        if post.identity.startswith("rotation:") and prior_id.startswith("rotation:"):
            if post.identity.split(":")[1] != prior_id.split(":")[1]:
                continue
        if prior.get("delivered"):
            entry["delivered"] = True
            entry["telegram_message_id"] = prior.get("telegram_message_id")
            for field in ("telegram_delivered_at", "telegram_verification_source",
                          "telegram_delivery_format", "telegram_photo_message_id",
                          "telegram_text_message_id"):
                if field in prior:
                    entry[field] = prior[field]
        if prior.get("discord_delivered"):
            entry["discord_delivered"] = True
            entry["discord_message_id"] = prior.get("discord_message_id")
            if prior.get("discord_delivered_at"):
                entry["discord_delivered_at"] = prior["discord_delivered_at"]
        if (prior.get("telegram_delivery_format") == "inline-photo-and-text"
                and not prior.get("delivered") and
                (prior.get("telegram_photo_message_id") or prior.get("telegram_send_pending"))):
            alias_partial_telegram = True
        elif prior.get("telegram_send_pending"):
            entry["telegram_send_pending"] = True
        if prior.get("discord_send_pending"):
            entry["discord_send_pending"] = True
    if (entry.get("telegram_photo_message_id") and not entry.get("delivered")
            and original_digest != digest):
        raise RuntimeError("Telegram graphic already sent; retry must use its original copy")
    # Keep the original source digest for duplicate and retry contracts.
    # Freeze the outbound text separately before any transport call.
    if os.getenv("FPL_REFRESHED_ONLY", "").lower() == "true" and os.getenv("GITHUB_EVENT_NAME") in ("schedule", "workflow_dispatch"):
        from .numbered_copy import manager_copy
        frozen = entry.get("manager_copy")
        if frozen is None and not entry:
            candidate = manager_copy(post.identity, post.caption, post.gameweek)
            if candidate != post.caption:
                frozen = entry["manager_copy"] = candidate
        if frozen is not None:
            post = replace(post, caption=frozen, telegram_copy=frozen)
    entry["caption_sha256"] = digest
    errors: list[str] = []
    for platform, enabled in (("telegram", send_telegram), ("discord", send_discord and not telegram_only())):
        if not enabled:
            continue
        already = bool(entry.get("delivered")) if platform == "telegram" else bool(entry.get("discord_delivered"))
        if already:
            continue
        if (platform == "telegram" and
                (entry.get("telegram_send_pending") or alias_partial_telegram)) or (
                platform == "discord" and entry.get("discord_send_pending")):
            # No Telegram Bot API method can query bot-authored chat history by
            # immutable post identity. Manual receipt reconciliation is needed.
            errors.append(platform + "-acceptance-uncertain; manual reconciliation required")
            continue
        from .telegram import TelegramClient
        # Live transports checkpoint intent BEFORE the remote API call. Stubs
        # remain test-only and do not acquire a false production receipt.
        live_transport = (isinstance(telegram, TelegramClient) if platform == "telegram"
                          else isinstance(discord, DiscordWebhookClient))
        split = (platform == "telegram" and live_transport and post.image is not None)
        if split and (len(post.caption) > 4000 or not telegram.chat_id):
            errors.append("telegram copy or destination is invalid")
            continue
        photo_id = entry.get("telegram_photo_message_id") if split else None
        if live_transport and platform == "telegram" and not photo_id:
            from .telegram_spacing import require_ready
            require_ready()
        if live_transport:
            entry[platform + "_send_pending"] = True
            if platform == "telegram":
                entry["telegram_uncertain_at"] = now_iso or datetime.now(timezone.utc).isoformat()
                entry["telegram_verification_required"] = True
                if split:
                    entry["telegram_delivery_format"] = "inline-photo-and-text"
                    entry["telegram_pending_part"] = "text" if photo_id else "photo"
            journal[post.identity] = entry
            save_journal(journal_path, journal)
        try:
            if platform == "telegram":
                if split:
                    if not photo_id:
                        photo_id = telegram.send_inline_board(post.image)
                        entry["telegram_photo_message_id"] = photo_id
                        entry["telegram_pending_part"] = "text"
                        journal[post.identity] = entry
                        save_journal(journal_path, journal)
                    entry["telegram_text_message_id"] = telegram.send_board_copy(post.telegram_copy or post.caption)
                    entry.pop("telegram_pending_part", None)
                    message_id = photo_id
                elif post.image is None:
                    message_id = telegram.send_text(post.telegram_copy or post.caption)
                elif post.telegram_document:
                    message_id = telegram.send_shared_document(post.image, post.caption, post.title, post.gameweek)
                else:
                    # Preserve legacy formatting for single-platform calls,
                    # but new unified delivery uses exact copy-ready captions.
                    send = getattr(telegram, "send_shared_png", telegram.send_png)
                    message_id = send(post.image, post.caption, post.title, post.gameweek)
                record_telegram_receipt(entry, message_id)
            else:
                message_id = discord.send(post)
                entry.update({"discord_delivered": True, "discord_message_id": str(message_id),
                              "discord_delivered_at": datetime.now(timezone.utc).isoformat()})
                entry.pop("discord_send_pending", None)
        except (RuntimeError, ValueError, OSError, requests.RequestException) as exc:
            # A failed destination must not block the other destination. Do not
            # include external exception messages (which can include secrets).
            from .telegram import TelegramDeliveryError
            if (platform == "telegram" and
                    getattr(exc, "confirmed_rejection", False)) or (
                    platform == "discord" and isinstance(exc, DeliveryRejected)):
                entry.pop(platform + "_send_pending", None)
                if platform == "telegram":
                    entry.pop("telegram_uncertain_at", None)
                    entry.pop("telegram_verification_required", None)
                journal[post.identity] = entry
                save_journal(journal_path, journal)
            if isinstance(exc, TelegramDeliveryError):
                print(str(exc))
            if platform == "telegram" and (isinstance(exc, DeliveryUncertain)
                    or getattr(exc, "delivery_uncertain", False)):
                entry["telegram_send_pending"] = True
                entry["telegram_verification_required"] = True
                entry["telegram_uncertain_at"] = now_iso or datetime.now(timezone.utc).isoformat()
                journal[post.identity] = entry
                save_journal(journal_path, journal)
            if platform == "discord" and (
                    isinstance(exc, (requests.RequestException, DeliveryUncertain)) or
                    (isinstance(discord, DiscordWebhookClient) and
                     not isinstance(exc, DeliveryRejected))):
                # Discord 5xx/timeout may still have accepted the original.
                # Confirmed 4xx rejection is handled by the transport class.
                entry["discord_send_pending"] = True
                journal[post.identity] = entry
                save_journal(journal_path, journal)
            errors.append(f"{platform} {type(exc).__name__}")
            continue
        entry.update({"timestamp": now_iso, "gameweek": post.gameweek,
                      "source": post.source, "source_url": post.source_url})
        journal[post.identity] = entry
        save_journal(journal_path, journal)
        if platform == "telegram" and live_transport and post.image is not None:
            export_confirmed(post.identity, [post.image], post.telegram_copy or post.caption, [entry])
    if errors:
        raise RuntimeError("Partial delivery; retained successful receipts: " + ", ".join(errors))
    # Also record a skipped duplicate identity without sending a second copy.
    if journal.get(post.identity) != entry:
        journal[post.identity] = entry
        save_journal(journal_path, journal)
    return entry


def publish_album(identity,images,caption,journal_path,telegram,discord,now_iso=''):
    with _receipt_lock(journal_path):
        return _publish_album_locked(identity,images,caption,journal_path,telegram,discord,now_iso)


def _publish_album_locked(identity,images,caption,journal_path,telegram,discord,now_iso):
    journal=load_journal(journal_path);errors=[]
    digest=_caption_digest(caption)
    keys=[f'{identity}:page{i+1}' for i in range(len(images))]
    rows=[dict(journal.get(key,{})) for key in keys]
    if not any(k in journal for k in keys):
        for key, old in journal.items():
            if key in keys or not isinstance(old,dict):
                continue
            if old.get("album_caption_sha256")==digest and (
                    old.get("delivered") or old.get("discord_delivered") or
                    old.get("telegram_album_pending") or old.get("discord_album_pending") or
                    old.get("telegram_photo_message_id")):
                raise RuntimeError("Equivalent album already published/pending; refusing duplicate")
    if os.getenv("FPL_REFRESHED_ONLY", "").lower() == "true" and os.getenv("GITHUB_EVENT_NAME") in ("schedule", "workflow_dispatch"):
        from .numbered_copy import manager_copy
        frozen = next((row.get("manager_copy") for row in rows if row.get("manager_copy")), None)
        if frozen is None and not any(rows):
            candidate = manager_copy(identity, caption)
            if candidate != caption:
                frozen = candidate
        if frozen is not None:
            caption = frozen
            for row in rows:
                row["manager_copy"] = frozen
    for platform in ('telegram', 'discord') if discord is not None and not telegram_only() else ('telegram',):
        flag='delivered' if platform=='telegram' else 'discord_delivered'
        if all(row.get(flag) for row in rows):continue
        if any(row.get(flag) for row in rows):
            raise RuntimeError('Legacy partial page group cannot be replayed as a new album')
        pending=platform+'_album_pending'
        if any(row.get(pending) for row in rows):
            errors.append(platform+' acceptance uncertain; reconcile before retry')
            continue
        from .telegram import TelegramClient
        split = platform == "telegram" and isinstance(telegram, TelegramClient)
        ids = [row.get("telegram_photo_message_id") for row in rows] if split else []
        if split and (not 2 <= len(images) <= 10 or not caption.strip() or len(caption) > 4000
                      or not telegram.chat_id):
            errors.append("telegram invalid album or copy")
            continue
        if any(ids) and (not all(ids) or any(row.get("album_caption_sha256") != digest for row in rows)):
            errors.append("telegram album already started; original pages and copy required")
            continue
        if platform == "telegram" and not (ids and all(ids)):
            from .telegram_spacing import require_ready
            require_ready()
        # Persist before the external call: even process termination must not
        # silently replay an album whose receipt may have been lost.
        for key,row in zip(keys,rows):
            row[pending]=True;row['album_caption_sha256']=digest;journal[key]=row
            if platform == "telegram":
                row["telegram_verification_required"] = True
                row["telegram_uncertain_at"] = now_iso or datetime.now(timezone.utc).isoformat()
        save_journal(journal_path,journal)
        try:
            if split:
                if not all(ids):
                    ids = telegram.send_inline_album(images)
                    for row, photo_id in zip(rows, ids):
                        row.update(telegram_photo_message_id=photo_id, telegram_pending_part="text",
                                   telegram_delivery_format="inline-photo-and-text")
                    save_journal(journal_path, journal)
                text_id = telegram.send_board_copy(caption)
                for row in rows:
                    row["telegram_text_message_id"] = text_id
                    row.pop("telegram_pending_part", None)
            else:
                ids = (telegram.send_album(images, caption) if platform == "telegram"
                       else [discord.send_album(images, caption)] * len(images))
            if len(ids)!=len(images):raise RuntimeError('Album receipt count mismatch')
            if platform == 'telegram' and any(type(value) is not int or value <= 0 for value in ids):
                raise DeliveryUncertain('Telegram album receipt has an invalid message ID')
            for key,row,message_id in zip(keys,rows,ids):
                if platform == 'telegram':
                    record_telegram_receipt(row, message_id)
                else:
                    row[flag]=True
                    row.pop(pending,None)
                    row['discord_message_id']=message_id
                    row['discord_delivered_at']=datetime.now(timezone.utc).isoformat()
                row['timestamp']=now_iso;row['caption_once_album']=True
                row['album_caption_sha256']=digest;journal[key]=row
            save_journal(journal_path,journal)
            if platform == "telegram" and split:
                export_confirmed(identity, images, caption, rows)
        except (RuntimeError,ValueError,OSError,requests.RequestException) as exc:
            if isinstance(exc,DeliveryRejected) or getattr(exc,'confirmed_rejection',False):
                for key,row in zip(keys,rows):
                    row.pop(pending,None);journal[key]=row
                    if platform == "telegram":
                        row.pop("telegram_uncertain_at", None)
                        row.pop("telegram_verification_required", None)
                save_journal(journal_path,journal)
            errors.append(platform+' '+type(exc).__name__)
    if errors:raise RuntimeError('Partial delivery; retained album receipts: '+', '.join(errors))
    return rows
