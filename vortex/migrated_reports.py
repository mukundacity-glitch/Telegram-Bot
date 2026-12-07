"""Supplemental verified reports, using the existing serialized Telegram publisher."""
from datetime import datetime, timezone, timedelta
from pathlib import Path
import hashlib
import json
import os
import subprocess
from tempfile import TemporaryDirectory
from PIL import Image

from .graphic_numbers import MIGRATED_REPORT_KEYS, stamp
from .publishing_window import allowed
from .telegram_spacing import GAP, blocked_until, checkpoint
from .telegram import TelegramClient
from .syndication import load_journal, save_journal

ROOT = Path(__file__).resolve().parents[1]
QUEUE = ROOT / ".fpl-reports" / "delivery_queue"
RECEIPTS = ROOT / "state" / "migrated_report_deliveries.json"


def verified_files(folder, row):
    images, texts = [], []
    for name, expected in sorted(row["hashes"].items()):
        if Path(name).name != name:
            raise ValueError("Unsafe report filename")
        path = folder / name
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError("Report hash mismatch")
        if path.suffix == ".png":
            if path.stat().st_size > 10_000_000:
                raise ValueError("Report PNG too large for Telegram")
            with Image.open(path) as image:
                if image.format != "PNG" or sum(image.size) > 10000:
                    raise ValueError("Invalid report PNG")
                image.verify()
            images.append(path)
        elif path.suffix == ".txt":
            texts.append(path.read_text(encoding="utf-8").strip())
    caption = "\n\n".join(texts)
    if not 1 <= len(images) <= 10 or not 1 <= len(caption) <= 1024:
        raise ValueError("Incomplete Telegram graphic/caption")
    return images, caption


def gap_available(report, now, started_at=None):
    from .wednesday_slots import active as refreshed_wed
    from .thursday_slots import active as refreshed_thu
    from .friday_slots import active as refreshed_fri
    if refreshed_wed(now) or refreshed_thu(now) or refreshed_fri(now):
        return False
    if (not allowed(now) or blocked_until(now) or not report.get("queue_enumerated")
            or report.get("posts_due") != report.get("posts_processed", 0)
            or report.get("queue_items_unprocessed", 0) != 0
            or report.get("new_posts") or report.get("posts_generated")
            or report.get("posts_failed") or report.get("posts_retry_pending")
            or report.get("source_error")
            or report.get("status") != "no-new-verified-content"):
        return False
    stamp = datetime.fromisoformat(report["at"])
    if started_at is not None and stamp < started_at:
        return False
    if not timedelta(0) <= now - stamp <= timedelta(minutes=10):
        return False
    upcoming = (report.get("next_due") or {}).get("trigger")
    if not upcoming or datetime.fromisoformat(upcoming) < now + GAP + timedelta(minutes=5):
        return False
    # Do not consume a known daily research/publishing window as spare time.
    return True


def persist():
    subprocess.run(["bash", ".github/scripts/persist-publishing-receipts.sh"],
                   cwd=ROOT, check=True, timeout=120)


def run(now=None, *, client=None, clock=None, started_at=None):
    clock = clock or (lambda: datetime.now(timezone.utc))
    now = now or clock()
    if os.getenv("FPL_MIGRATED_REPORTS_ENABLED") != "true":
        return 0
    if os.getenv("GITHUB_REF") != "refs/heads/main" or os.getenv("GITHUB_EVENT_NAME") != "schedule":
        return 0
    report_path = ROOT / "state" / "scheduled_dispatch_status.json"
    if not report_path.is_file():
        return 0
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if not isinstance(report, dict):
        raise RuntimeError("Invalid scheduled dispatch report; refusing unsafe delivery")
    if not gap_available(report, now, started_at):
        return 0
    prior = load_journal(RECEIPTS)
    rows = []
    for path in QUEUE.glob("*/receipt.json"):
        row = json.loads(path.read_text())
        from .daily_price_schedule import enabled as new_daily_prices
        if new_daily_prices() and row.get("kind") == "price":
            continue  # #61 is now the direct confirmed Telegram/Discord board.
        if datetime.fromisoformat(row["due"]) <= now < datetime.fromisoformat(row["expires"]):
            if not any(old.get("status") != "rejected" and
                       (identity == row["key"] or old.get("content_key") == row["content_key"])
                       for identity, old in prior.items()):
                rows.append((row["expires"], row["due"], row["key"], path.parent, row))
    if not rows:
        return 0
    _, _, key, folder, row = min(rows)
    images, caption = verified_files(folder, row)
    # Verify the original queue hashes first. Stamp disposable delivery copies
    # before reserving a Telegram slot; never rewrite the queued source files.
    edition = MIGRATED_REPORT_KEYS.get(row.get("kind"))
    with TemporaryDirectory() as temp:
        images = [stamp(image, edition, Path(temp) / image.name, required=True) for image in images]
        if any(image.stat().st_size > 10_000_000 for image in images):
            raise ValueError("Numbered report PNG too large for Telegram")
        return deliver(images, caption, key, row, prior, report, started_at, clock, client)


def deliver(images, caption, key, row, prior, report, started_at, clock, client):
    client = client or TelegramClient()
    client.verify_destination()
    now = clock()
    if not gap_available(report, now, started_at) or now >= datetime.fromisoformat(row["expires"]):
        return 0
    # Commit a pre-send fence before any external write. A crash or ambiguous
    # response requires reconciliation, rather than a duplicate post.
    prior[key] = {"status": "attempted", "content_key": row["content_key"], "timestamp": now.isoformat()}
    save_journal(RECEIPTS, prior)
    checkpoint(now, timedelta(minutes=5))
    persist()
    try:
        # The shared client enforces the cooldown. We already reserved this
        # exact slot under the existing single-publisher lock, so use its
        # low-level guarded request without a second cooldown reservation.
        from contextlib import ExitStack
        with ExitStack() as stack:
            files = {f"photo{i}": (image.name, stack.enter_context(image.open("rb")), "image/png")
                     for i, image in enumerate(images)}
            if len(images) == 1:
                payload = client._request("sendPhoto", {"chat_id": client.chat_id, "caption": caption},
                                          {"photo": files["photo0"]})
                ids = [payload["result"]["message_id"]]
            else:
                media = [{"type": "photo", "media": f"attach://photo{i}",
                          **({"caption": caption} if i == 0 else {})} for i in range(len(images))]
                payload = client._request("sendMediaGroup", {"chat_id": client.chat_id, "media": json.dumps(media)}, files)
                ids = [item["message_id"] for item in payload["result"]]
        if len(ids) != len(images) or any(type(i) is not int or i <= 0 for i in ids):
            raise RuntimeError("Telegram delivery receipt incomplete")
        prior[key].update(status="confirmed", telegram_message_ids=ids, delivered=True,
                          telegram_message_id=ids[0], telegram_delivered_at=clock().isoformat())
        save_journal(RECEIPTS, prior)
    except Exception as exc:
        # Retry only an explicit rejection. Network uncertainty or an invalid
        # acknowledgement retains the pre-send fence for manual reconciliation.
        if getattr(exc, "confirmed_rejection", False):
            prior[key].update(status="rejected", failure_type=type(exc).__name__)
            save_journal(RECEIPTS, prior)
        else:
            print("::error::Migrated Telegram acceptance uncertain; reconcile receipt before retrying.")
        raise
    finally:
        checkpoint(clock())
        persist()
    print("Confirmed migrated Telegram report:", key, "Telegram message IDs:", ids)
    return 1


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--started-at", type=int, required=True,
                        help="Start of the current serialized native dispatch pass")
    args = parser.parse_args()
    run(started_at=datetime.fromtimestamp(args.started_at, timezone.utc))
