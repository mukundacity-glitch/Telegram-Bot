"""Reconcile a single pending outbox photo after an operator checks Telegram history."""

import json
import os
from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from .outbox import RECEIPTS, validate
from .syndication import _receipt_lock, load_journal, record_telegram_receipt, save_journal
from .telegram import TelegramClient


def reconcile(post_id, *, observed_at, message_id=None, delivered_at=None, resend=None,
              journal_path=RECEIPTS):
    """Record a history match or perform one verified-absence resend under the receipt lock."""
    with _receipt_lock(journal_path):
        journal = load_journal(journal_path)
        entry = journal.get(post_id, {})
        if entry.get("telegram_message_id") and entry.get("delivered"):
            if message_id is not None and message_id != entry["telegram_message_id"]:
                raise ValueError("Ledger already confirms a different Telegram message ID")
            return entry["telegram_message_id"]
        if entry.get("telegram_delivery_format") == "inline-photo-and-text":
            raise ValueError("Split Telegram delivery requires separate photo and text reconciliation")
        if not entry.get("telegram_send_pending") or entry.get("telegram_message_id"):
            raise ValueError("Reconciliation requires a pending photo with no Telegram message ID")
        checked_at = datetime.fromisoformat(observed_at)
        if checked_at.tzinfo is None or not (
            datetime.fromisoformat(entry["telegram_uncertain_at"]) <= checked_at <= datetime.now(timezone.utc)
        ):
            raise ValueError("History check timestamp must cover the uncertain send and include its timezone")
        if resend is not None:
            from .telegram_spacing import require_ready
            require_ready()
            if entry.get("telegram_reconciliation_resend_at"):
                raise ValueError("Reconciliation resend already attempted. Check Telegram history again")
            entry.update(telegram_history_checked_at=observed_at,
                         telegram_reconciliation_resend_at=datetime.now(timezone.utc).isoformat())
            save_journal(journal_path, journal)
            message_id = resend()
            record_telegram_receipt(entry, message_id)
        else:
            posted_at = datetime.fromisoformat(delivered_at)
            if posted_at.tzinfo is None or posted_at > checked_at:
                raise ValueError("Telegram message timestamp must precede the history check and include its timezone")
            record_telegram_receipt(entry, message_id, delivered_at=delivered_at,
                                    verification_source="operator-verified-telegram-history")
            entry["telegram_history_checked_at"] = observed_at
        save_journal(journal_path, journal)
        return message_id


def reconcile_split_found(post_id, *, observed_at, photo_id, text_id, delivered_at,
                          journal_path):
    """Record verified split receipts. Never send or edit Telegram here."""
    if type(photo_id) is not int or photo_id <= 0:
        raise ValueError("Provide a positive Telegram photo message ID")
    if text_id is not None and (type(text_id) is not int or text_id <= photo_id):
        raise ValueError("Provide distinct positive Telegram IDs in photo-then-text order")
    checked_at = datetime.fromisoformat(observed_at)
    posted_at = datetime.fromisoformat(delivered_at)
    if (checked_at.tzinfo is None or posted_at.tzinfo is None
            or not posted_at <= checked_at <= datetime.now(timezone.utc)):
        raise ValueError("Delivery and history check must be ordered and include timezones")

    with _receipt_lock(journal_path):
        journal = load_journal(journal_path)
        entry = journal.get(post_id, {})
        if entry.get("telegram_delivery_format") != "inline-photo-and-text":
            raise ValueError("This delivery is not a split Telegram graphic and text")
        for field, expected in (("telegram_message_id", photo_id),
                                ("telegram_photo_message_id", photo_id),
                                ("telegram_text_message_id", text_id)):
            if entry.get(field) is not None and entry[field] != expected:
                raise ValueError("History evidence conflicts with a confirmed receipt")
        if entry.get("delivered"):
            if entry.get("telegram_photo_message_id") == photo_id and entry.get("telegram_text_message_id") == text_id:
                return photo_id
            raise ValueError("Existing delivery does not confirm both split receipts")
        if not entry.get("telegram_send_pending"):
            if (text_id is None and entry.get("telegram_photo_message_id") == photo_id
                    and entry.get("telegram_photo_verified_at")):
                return photo_id
            raise ValueError("No pending Telegram acceptance to reconcile")
        if text_id is None and entry.get("telegram_pending_part") != "photo":
            raise ValueError("Text acceptance is uncertain; photo evidence alone cannot clear it")
        uncertain_at = datetime.fromisoformat(entry["telegram_uncertain_at"])
        if uncertain_at.tzinfo is None or posted_at < uncertain_at.replace(microsecond=0):
            raise ValueError("History evidence must cover the original uncertain send")
        entry.update(telegram_photo_message_id=photo_id, telegram_history_checked_at=observed_at)
        entry.pop("telegram_pending_part", None)
        if text_id is not None:
            entry["telegram_text_message_id"] = text_id
            record_telegram_receipt(entry, photo_id, delivered_at=delivered_at,
                                    verification_source="operator-verified-telegram-history")
        else:
            # The live sender persists a photo ID before attempting text. Since
            # the checkpoint was still on the photo, normal eligibility can
            # safely resume the frozen copy only, never repeat the photo.
            entry["telegram_photo_verified_at"] = observed_at
            for field in ("telegram_send_pending", "telegram_uncertain_at",
                          "telegram_verification_required"):
                entry.pop(field, None)
        save_journal(journal_path, journal)
        return photo_id


def archived_photo(root, revision, filename, post_id):
    if not re.fullmatch(r"[0-9a-f]{40}", revision) or not re.fullmatch(r"[a-z0-9-]+\.json", filename):
        raise ValueError("Use a full commit SHA and a single outbox JSON filename")

    def read(path):
        return subprocess.check_output(["git", "show", f"{revision}:{path}"])

    record = json.loads(read(f"outbox/{filename}"))
    if len(record.get("images", [])) != 1:
        raise ValueError("This reconciliation command supports one photo")
    relative = Path(record["images"][0])
    if relative.parent != Path("outbox/assets") or relative.suffix != ".png":
        raise ValueError("Archived graphic must be a single outbox PNG")
    image = root / relative
    image.parent.mkdir(parents=True)
    image.write_bytes(read(relative.as_posix()))
    original_time = datetime.fromisoformat(record["generated_at"])
    identity, images, _ = validate(record, root=root, now=original_time)
    if f"{identity}:page1" != post_id:
        raise ValueError("Archive identity does not match the pending receipt")
    return record, images[0]


def main():
    evidence = json.loads(os.environ["TELEGRAM_RECONCILIATION"])
    post_id = evidence["post_id"]
    checked_at = evidence["history_checked_at"]
    if evidence["outcome"] == "found":
        message_id = reconcile(post_id, observed_at=checked_at,
                               message_id=evidence["message_id"], delivered_at=evidence["delivered_at"])
    elif evidence["outcome"] in {"split-found", "split-photo-found"}:
        # Only the two known production journals are available; do not accept a
        # filesystem path or perform an outbound send for split findings.
        journals = {"numbered": Path("state/deliveries.json"), "outbox": RECEIPTS}
        journal = journals.get(evidence.get("journal"))
        if journal is None:
            raise ValueError("Split reconciliation requires journal numbered or outbox")
        if evidence["outcome"] == "split-found" and type(evidence["text_message_id"]) is not int:
            raise ValueError("Split reconciliation requires a confirmed text message ID")
        message_id = reconcile_split_found(
            post_id, observed_at=checked_at, photo_id=evidence["photo_message_id"],
            text_id=(evidence["text_message_id"] if evidence["outcome"] == "split-found" else None),
            delivered_at=evidence["delivered_at"],
            journal_path=journal)
    elif evidence["outcome"] == "absent":
        with TemporaryDirectory() as archive:
            record, image = archived_photo(Path(archive), evidence["revision"], evidence["outbox_file"], post_id)
            telegram = TelegramClient()
            if telegram.destination_type() != "channel":
                raise ValueError("Configured Telegram destination must be the verified channel for a recovery send")

            def resend():
                return telegram.send_shared_png(image, record["caption"], record["title"], record["gameweek"])

            message_id = reconcile(post_id, observed_at=checked_at, resend=resend)
    else:
        raise ValueError("Telegram history outcome must be found, split-found, split-photo-found, or absent")
    print(f"Confirmed Telegram message ID {message_id}")


if __name__ == "__main__":
    main()

