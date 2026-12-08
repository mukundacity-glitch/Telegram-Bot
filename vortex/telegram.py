"""Telegram Bot API delivery; tokens never logged."""
from __future__ import annotations

import json
import html
from io import BytesIO
import os
import time
from pathlib import Path
from typing import Any

import requests

from .telegram_copy import fit_copy


class TelegramDeliveryError(RuntimeError):
    """Safe diagnostic code; never includes token, chat ID or API response."""


def rejection_code(status, payload):
    description = str(payload.get("description", "")).casefold() if isinstance(payload, dict) else ""
    for text, code in (("chat not found", "chat-not-found"),
                       ("bot was blocked", "bot-blocked"),
                       ("bot can't send messages to bots", "target-is-another-bot"),
                       ("not enough rights", "posting-permission-missing"),
                       ("not a member", "bot-not-in-target-chat"),
                       ("wrong file", "invalid-photo"),
                       ("caption is too long", "caption-too-long")):
        if text in description:
            return code
    return {401: "invalid-bot-token", 403: "target-access-denied", 429: "rate-limited"}.get(status, f"http-{status}")


SEND_METHODS = frozenset({"sendMessage", "sendPhoto", "sendMediaGroup", "sendDocument"})
GUARDED_MEDIA_METHODS = SEND_METHODS | {"editMessageMedia"}


class TelegramClient:
    def __init__(self, token: str | None = None, chat_id: str | None = None):
        self.token = token or os.environ.get("TELEGRAM_BOT_TOKEN", "")
        self.chat_id = chat_id or os.environ.get("TELEGRAM_CHAT_ID", "")
        if not self.token:
            raise ValueError("TELEGRAM_BOT_TOKEN secret is not configured")
        self.base_url = f"https://api.telegram.org/bot{self.token}"

    def _post(self, method: str, data: dict[str, Any], files: dict[str, Any] | None = None) -> dict[str, Any]:
        if method in SEND_METHODS:
            from datetime import datetime, timezone
            from .publishing_window import assert_allowed, is_press_delivery
            from .telegram_spacing import IN_FLIGHT, checkpoint, enabled, require_ready

            if enabled():
                assert_allowed()
                now = datetime.now(timezone.utc)
                if not is_press_delivery():
                    require_ready(now)
                checkpoint(now, IN_FLIGHT)
                try:
                    return self._request(method, data, files)
                finally:
                    checkpoint(datetime.now(timezone.utc))
        return self._request(method, data, files)

    def _request(self, method: str, data: dict[str, Any], files: dict[str, Any] | None = None) -> dict[str, Any]:
        from .publishing_window import assert_allowed
        try:
            for attempt in range(3):
                if method in GUARDED_MEDIA_METHODS:
                    assert_allowed()  # A rate-limit retry can cross into quiet hour.
                if files:
                    for part in files.values():
                        stream = part[1] if isinstance(part, tuple) else part
                        if hasattr(stream, "seek"):
                            stream.seek(0)
                # Split connection and response limits: image uploads may need more
                # than one minute for Telegram to acknowledge a successful send.
                try:
                    response = requests.post(f"{self.base_url}/{method}", data=data,
                                             files=files, timeout=(15, 120))
                except requests.ConnectTimeout:
                    if attempt < 2:
                        time.sleep(1)
                        continue
                    error = TelegramDeliveryError(f"Telegram {method}: connection timed out")
                    error.confirmed_rejection = True  # No connection was established.
                    raise error from None
                status = getattr(response, "status_code", 200)
                # An HTTP 5xx after a write may mean Telegram accepted the message.
                # Only rate-limit rejections (429) may be retried for sends.
                if (status == 429 or (method not in GUARDED_MEDIA_METHODS and status in (500, 502, 503, 504))) and attempt < 2:
                    try:
                        delay = float(response.json().get("parameters", {}).get("retry_after", 2 ** (attempt + 1)))
                    except (ValueError, TypeError, AttributeError):
                        delay = 2 ** (attempt + 1)
                    # Respect long rate limits by deferring to the next scheduled
                    # check, rather than retrying earlier than Telegram permits.
                    if delay > 30:
                        break
                    time.sleep(max(1, delay))
                    continue
                break
            response.raise_for_status()
            payload = response.json()
        except requests.HTTPError as error:
            # Never print response bodies or destination identifiers.
            status = error.response.status_code if error.response is not None else "unknown"
            try:
                detail = error.response.json() if error.response is not None else {}
            except ValueError:
                detail = {}
            error = TelegramDeliveryError(f"Telegram {method}: {rejection_code(status, detail)}")
            error.confirmed_rejection = isinstance(status,int) and 400 <= status < 500
            # Telegram can accept a request before a 5xx response is observed.
            # Treat terminal server errors as uncertain, never as proof of no post.
            error.delivery_uncertain = not error.confirmed_rejection
            raise error from None
        except (requests.RequestException, ValueError) as error:
            # ReadTimeout / invalid JSON do not prove the photo was rejected.
            # A rerun must not blindly upload another copy of the same graphic.
            wrapped = TelegramDeliveryError(
                f"Telegram {method} network or JSON failure ({type(error).__name__})")
            wrapped.delivery_uncertain = True
            raise wrapped from None
        if not isinstance(payload, dict) or not payload.get("ok"):
            status = payload.get("error_code", "unknown") if isinstance(payload, dict) else "unknown"
            error = TelegramDeliveryError(f"Telegram {method}: {rejection_code(status, payload)}")
            error.confirmed_rejection = isinstance(status,int) and 400 <= status < 500
            error.delivery_uncertain = not error.confirmed_rejection
            raise error
        return payload

    def _destination(self) -> dict[str, Any]:
        if self.get_bot_username().casefold() != "fplvortexdailybot":
            raise TelegramDeliveryError("Telegram preflight: wrong-bot-token")
        payload = self._post("getChat", {"chat_id": self.chat_id})
        chat = payload.get("result", {})
        if chat.get("username", "").casefold() == "fplvortexdailybot":
            raise TelegramDeliveryError("Telegram preflight: destination-is-bot-itself")
        kind = str(chat.get("type") or "unknown")
        if kind not in ("private", "group", "supergroup", "channel"):
            raise TelegramDeliveryError("Telegram preflight: unknown-destination-type")
        return chat

    def destination_type(self) -> str:
        return self._destination()["type"]

    def verify_destination(self) -> None:
        """Read-only identity/destination checks, with no IDs in logs."""
        chat = self._destination()
        kind = chat["type"]
        # Never display numeric chat IDs, bot tokens, or private group titles.
        print("Telegram preflight: bot verified; configured destination type=" + kind)
        if kind == "channel":
            public_name = str(chat.get("username") or "")
            print("Telegram preflight: public channel handle=" +
                  ("@" + public_name if public_name else "(no public username)"))
        elif kind == "private":
            print("::warning::Telegram target is a PRIVATE CHAT. If the audience is a channel, set TELEGRAM_CHAT_ID to that channel's ID.")

    def get_bot_username(self) -> str:
        try:
            for attempt in range(3):
                response = requests.get(f"{self.base_url}/getMe", timeout=25)
                if getattr(response, "status_code", 200) in (500, 502, 503, 504) and attempt < 2:
                    time.sleep(2 ** (attempt + 1))
                    continue
                break
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError):
            raise RuntimeError("Telegram getMe failed; verify TELEGRAM_BOT_TOKEN") from None
        result = payload.get("result", {}) if isinstance(payload, dict) else {}
        if not isinstance(payload, dict) or not payload.get("ok") or not isinstance(result, dict) or not result.get("username"):
            raise RuntimeError("Telegram getMe did not return a valid bot username")
        return str(result["username"])

    def discover_chats(self) -> list[dict[str, Any]]:
        try:
            response = requests.get(f"{self.base_url}/getUpdates", timeout=25)
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError):
            raise RuntimeError("Telegram getUpdates failed; confirm bot token and webhook settings") from None
        if not payload.get("ok"):
            raise RuntimeError("Telegram rejected getUpdates; disable an existing webhook if configured")
        chats: dict[str, dict[str, Any]] = {}
        for update in payload.get("result", []):
            message = update.get("message") or update.get("channel_post") or {}
            chat = message.get("chat", {}) if isinstance(message, dict) else {}
            if isinstance(chat, dict) and "id" in chat:
                chats[str(chat["id"])] = {"id": str(chat["id"]), "title": str(chat.get("title") or chat.get("first_name") or "Unknown"), "type": str(chat.get("type") or "unknown")}
        return list(chats.values())

    def send_text(self, text: str) -> int:
        if not self.chat_id:
            raise ValueError("TELEGRAM_CHAT_ID secret is not configured")
        payload = self._post("sendMessage", {"chat_id": self.chat_id, "text": fit_copy(text)})
        return int(payload["result"]["message_id"])

    @staticmethod
    def _board_preview(image: Path) -> BytesIO:
        """Prepare an inline, forwardable photo; keep the master untouched."""
        from PIL import Image
        try:
            with Image.open(image) as master:
                preview = master.convert("RGB")
            if max(preview.size) > 20 * min(preview.size):
                raise ValueError("Photo aspect ratio exceeds Telegram limits")
            preview.thumbnail((4096, 4096), Image.Resampling.LANCZOS)
            data = BytesIO()
            for quality in (96, 90, 82):
                data.seek(0)
                data.truncate()
                preview.save(data, format="JPEG", quality=quality, subsampling=0)
                if data.tell() <= 9_500_000:
                    break
            else:
                raise ValueError("Photo preview exceeds Telegram size limit")
            data.seek(0)
        except (OSError, ValueError, Image.DecompressionBombError):
            error = TelegramDeliveryError("Telegram inline board could not be prepared")
            error.confirmed_rejection = True
            raise error from None
        return data

    def send_inline_board(self, image: Path) -> int:
        with self._board_preview(image) as data:
            payload = self._post("sendPhoto", {"chat_id": self.chat_id},
                                 {"photo": (image.stem + ".jpg", data, "image/jpeg")})
        return self._board_message_id(payload, "photo")

    def send_inline_album(self, images: list[Path]) -> list[int]:
        from contextlib import ExitStack
        with ExitStack() as stack:
            files = {f"photo{i}": (path.stem + ".jpg", stack.enter_context(self._board_preview(path)), "image/jpeg")
                     for i, path in enumerate(images)}
            media = [{"type": "photo", "media": f"attach://{key}"} for key in files]
            payload = self._post("sendMediaGroup", {"chat_id": self.chat_id, "media": json.dumps(media)}, files)
        rows = payload.get("result")
        if not isinstance(rows, list) or len(rows) != len(images):
            error = TelegramDeliveryError("Telegram album acknowledgment incomplete")
            error.delivery_uncertain = True
            raise error
        return [self._board_message_id({"result": row}, "photo") for row in rows]

    def send_board_copy(self, text: str) -> int:
        """Complete an already-receipted photo's delivery as a separate message."""
        # The photo reserved the editorial slot. Do not apply a second 45-minute
        # delay to its companion, but still enforce publishing/deadline checks.
        payload = self._request("sendMessage", {"chat_id": self.chat_id, "text": fit_copy(text),
                                "link_preview_options": json.dumps({"is_disabled": True})})
        return self._board_message_id(payload, "text")

    @staticmethod
    def _board_message_id(payload, field):
        result = payload.get("result")
        if (not isinstance(result, dict) or type(result.get("message_id")) is not int
                or result["message_id"] <= 0 or not result.get(field)):
            error = TelegramDeliveryError("Telegram board acknowledgment incomplete")
            error.delivery_uncertain = True
            raise error
        return result["message_id"]

    def send_shared_png(self, image: Path, caption: str, title: str, gw: int, *, entities=None) -> int:
        """Send exact copy-ready caption in Telegram; identical to Discord text.

        This is opt-in for the shared news system only. Legacy Telegram
        send_png remains unchanged until verified production cutover.
        """
        if not self.chat_id:
            raise ValueError("TELEGRAM_CHAT_ID secret is not configured")
        if not image.is_file() or image.stat().st_size < 500:
            raise ValueError("Shared PNG is missing or unexpectedly small")
        if not caption.strip():
            raise ValueError("Shared Telegram caption is empty")
        shortened = fit_copy(caption)
        if shortened != caption:
            entities = None  # Precomputed offsets no longer describe this text.
        caption = shortened
        with image.open("rb") as source:
            data = self._post(
                "sendPhoto",
                {"chat_id": self.chat_id, "caption": caption,
                 **({"caption_entities": json.dumps(entities)} if entities else {})},
                {"photo": (image.name, source, "image/png")},
            )
        return int(data["result"]["message_id"])

    def send_shared_document(self, image: Path, caption: str, title: str, gw: int, *, entities=None) -> int:
        """Preserve one full-resolution PNG instead of forcing photo compression."""
        from .publishing_window import QuietHour

        if not self.chat_id or not image.is_file() or image.suffix.lower() != ".png":
            raise ValueError("Shared Telegram document needs a configured destination and PNG")
        if not 500 <= image.stat().st_size <= 19_000_000 or not caption.strip():
            raise ValueError("Invalid shared PNG attachment or caption")
        shortened = fit_copy(caption)
        if shortened != caption:
            entities = None
        caption = shortened
        try:
            with image.open("rb") as source:
                payload = self._post("sendDocument",
                    {"chat_id": self.chat_id, "caption": caption,
                     "disable_content_type_detection": True,
                     **({"caption_entities": json.dumps(entities)} if entities else {})},
                    {"document": (image.name, source, "image/png")})
        except QuietHour as exc:
            denied = TelegramDeliveryError(str(exc))
            denied.confirmed_rejection = True
            raise denied from None
        result = payload.get("result") or {}
        message_id = result.get("message_id")
        if type(message_id) is not int or message_id < 1 or not isinstance(result.get("document"), dict):
            error = TelegramDeliveryError("Telegram PNG document acknowledgment incomplete")
            error.delivery_uncertain = True
            raise error
        return message_id

    def send_album(self, images, caption):
        import json
        from contextlib import ExitStack
        if not 2 <= len(images) <= 10:
            raise ValueError('Invalid shared album size/caption')
        caption = fit_copy(caption)
        with ExitStack() as stack:
            files={f'photo{i}':(path.name,stack.enter_context(path.open('rb')),'image/png') for i,path in enumerate(images)}
            media=[{'type':'photo','media':f'attach://photo{i}',**({'caption':caption} if i==0 else {})} for i in range(len(images))]
            result=self._post('sendMediaGroup',{'chat_id':self.chat_id,'media':json.dumps(media)},files)
        rows=result.get('result')
        if not isinstance(rows,list) or len(rows)!=len(images) or any(type(row.get('message_id')) is not int for row in rows):
            raise RuntimeError('Telegram album did not confirm every page receipt')
        return [row['message_id'] for row in rows]

    def delete_shared_message(self, message_id: int) -> bool:
        """Explicitly retire a confirmed erroneous bot-owned Telegram message.

        Only an already-recorded message ID may be passed by the caller.
        The caller must also verify its receipt and report identity.
        """
        if not self.chat_id or type(message_id) is not int or message_id <= 0:
            raise ValueError("A configured Telegram chat and original post ID are required")
        payload = self._post("deleteMessage", {
            "chat_id": self.chat_id, "message_id": message_id,
        })
        if payload.get("result") is not True:
            raise TelegramDeliveryError("Telegram did not confirm message deletion")
        return True

    def edit_shared_png(self, image: Path, caption: str, message_id: int, *, entities=None, document=False) -> int:
        """Update the EXISTING Telegram photo in place, never publish a repeat.

        Telegram editMessageMedia returns the edited Message for chat_id
        targets (True is for inline-message edits). Require actual matching
        message ID before recording any edit as confirmed.
        """
        import json
        if not self.chat_id or type(message_id) is not int or message_id <= 0:
            raise ValueError("Existing Telegram chat and post ID are required")
        if not image.is_file() or image.stat().st_size < 500:
            raise ValueError("Cannot edit Telegram news with missing image")
        if len(caption.splitlines()) != 5 or len(caption) > 1024:
            raise ValueError("Updated caption must be five Telegram-sized lines")
        media = {"type": "document" if document else "photo", "media": "attach://edited_photo",
                 "caption": caption}
        if entities:
            media["caption_entities"] = entities
        with image.open("rb") as source:
            payload = self._post(
                "editMessageMedia",
                {"chat_id": self.chat_id, "message_id": message_id,
                 "media": json.dumps(media, ensure_ascii=False)},
                {"edited_photo": (image.name, source, "image/png")},
            )
        msg = payload.get("result")
        if not isinstance(msg, dict) or msg.get("message_id") != message_id:
            raise RuntimeError("Telegram edit did not confirm the original post ID")
        return message_id

    def send_png(self, image: Path, caption: str, title: str, gw: int) -> int:
        # Finished production captions already contain the hook and hashtags.
        # Preserve their exact five lines on Telegram, as on Discord.
        if len(caption.splitlines()) == 5 and len([
                word for word in caption.split() if word.startswith("#")]) == 4:
            return self.send_shared_png(image, caption, title, gw)
        if not self.chat_id:
            raise ValueError("TELEGRAM_CHAT_ID secret is not configured")
        if not image.exists() or image.stat().st_size < 500:
            raise ValueError("Image file missing or unexpectedly small")
        lines = [line.strip() for line in caption.splitlines() if line.strip()]
        hashtags = lines[-1] if lines and lines[-1].startswith("#") else ""
        story = lines[:-1] if hashtags else lines
        icons = ("📣", "👤", "📊", "🎯", "💬")
        body = "\n".join(f"{icons[index % len(icons)]} {html.escape(line)}" for index, line in enumerate(story))
        header = f"🦁 <b>FPL VORTEX • GW{gw}</b>\n<b>{html.escape(title)}</b>"
        message = f"{header}\n\n{body}"
        if hashtags:
            message += f"\n\n{html.escape(hashtags)}"
        visible = html.unescape(message.replace("<b>", "").replace("</b>", ""))
        shortened = fit_copy(visible)
        formatted = {"caption": message, "parse_mode": "HTML"} if shortened == visible else {"caption": shortened}
        with image.open("rb") as file_handle:
            payload = self._post(
                "sendPhoto",
                {"chat_id": self.chat_id, **formatted},
                {"photo": (image.name, file_handle, "image/png")},
            )
        return int(payload["result"]["message_id"])
