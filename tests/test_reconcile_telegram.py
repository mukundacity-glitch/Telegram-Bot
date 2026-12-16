from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

import pytest

from vortex.reconcile_telegram import reconcile
from vortex.syndication import load_journal, save_journal


def pending_receipt(tmp_path):
    path = tmp_path / "receipts.json"
    earlier = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    save_journal(path, {"exact-edition": {
        "telegram_send_pending": True,
        "telegram_uncertain_at": earlier,
        "discord_delivered": True,
        "discord_message_id": "discord-receipt",
    }})
    return path, earlier


def test_history_match_records_original_receipt(tmp_path):
    path, earlier = pending_receipt(tmp_path)
    checked = datetime.now(timezone.utc).isoformat()
    assert reconcile("exact-edition", observed_at=checked, message_id=124, delivered_at=earlier,
                     journal_path=path) == 124
    row = load_journal(path)["exact-edition"]
    assert row["telegram_message_id"] == 124
    assert row["telegram_delivered_at"] == earlier
    assert row["telegram_verification_source"] == "operator-verified-telegram-history"
    assert row["discord_message_id"] == "discord-receipt"
    assert row["delivered"] and not row.get("telegram_send_pending")


def test_confirmed_absence_sends_only_once_and_checkpoints_first(tmp_path):
    path, earlier = pending_receipt(tmp_path)

    def send():
        assert load_journal(path)["exact-edition"]["telegram_reconciliation_resend_at"]
        return 124

    assert reconcile("exact-edition", observed_at=earlier, resend=send, journal_path=path) == 124
    assert reconcile("exact-edition", observed_at=earlier, resend=lambda: pytest.fail("Duplicate send"),
                     journal_path=path) == 124
    row = load_journal(path)["exact-edition"]
    assert row["telegram_verification_source"] == "telegram-bot-api"
    assert row["telegram_message_id"] == 124 and not row.get("telegram_send_pending")


def test_uncertain_recovery_cannot_retry_blindly(tmp_path):
    path, earlier = pending_receipt(tmp_path)

    def unreadable_receipt():
        raise RuntimeError("Unknown delivery outcome")

    with pytest.raises(RuntimeError, match="Unknown delivery"):
        reconcile("exact-edition", observed_at=earlier, resend=unreadable_receipt, journal_path=path)
    with pytest.raises(ValueError, match="already attempted"):
        reconcile("exact-edition", observed_at=earlier, resend=lambda: pytest.fail("Duplicate send"),
                  journal_path=path)
    row = load_journal(path)["exact-edition"]
    assert not row.get("delivered") and row["telegram_send_pending"]



class SplitTelegramHistoryTests(unittest.TestCase):
    def setUp(self):
        from vortex.reconcile_telegram import reconcile_split_found
        self.reconcile = reconcile_split_found
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "deliveries.json"
        self.identity = "2026-12-10:thu-transfer-decisions"
        self.state = {
            "telegram_delivery_format": "inline-photo-and-text",
            "telegram_pending_part": "photo",
            "telegram_send_pending": True,
            "telegram_verification_required": True,
            "telegram_uncertain_at": "2026-12-10T20:23:01.426995+00:00",
            "discord_delivered": True,
            "discord_message_id": "confirmed-discord-receipt",
        }
        save_journal(self.path, {self.identity: self.state})
        self.evidence = dict(observed_at="2026-12-10T22:00:00+00:00",
                             delivered_at="2026-12-10T20:23:09+00:00",
                             photo_id=101, text_id=102, journal_path=self.path)

    def test_backtest_historical_split_attempt_with_both_operator_verified_ids(self):
        self.assertEqual(self.reconcile(self.identity, **self.evidence), 101)
        self.assertEqual(self.reconcile(self.identity, **self.evidence), 101)
        current = load_journal(self.path)[self.identity]
        self.assertTrue(current["delivered"])
        self.assertEqual((current["telegram_photo_message_id"], current["telegram_text_message_id"]),
                         (101, 102))
        self.assertEqual(current["discord_message_id"], "confirmed-discord-receipt")
        self.assertNotIn("telegram_send_pending", current)
        self.assertNotIn("telegram_pending_part", current)

    def test_missing_or_unrelated_history_never_clears_duplicate_fence(self):
        for update in ({"text_id": 101},
                       {"delivered_at": "2026-12-10T19:23:09+00:00"},
                       {"observed_at": "2026-12-10T20:22:00+00:00"}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                self.reconcile(self.identity, **(self.evidence | update))
            self.assertEqual(load_journal(self.path)[self.identity], self.state)

    def test_cannot_replace_confirmed_photo(self):
        self.state.update(telegram_photo_message_id=99, telegram_pending_part="text")
        save_journal(self.path, {self.identity: self.state})
        with self.assertRaisesRegex(ValueError, "conflicts"):
            self.reconcile(self.identity, **self.evidence)
        self.assertEqual(load_journal(self.path)[self.identity], self.state)

    def test_photo_only_resumes_copy_only_on_same_day_without_claiming_delivery(self):
        from datetime import date
        from vortex.fixture_dispatch import claim

        photo = self.evidence | {"text_id": None}
        self.assertEqual(self.reconcile(self.identity, **photo), 101)
        self.assertEqual(self.reconcile(self.identity, **photo), 101)
        data = load_journal(self.path)
        entry = data[self.identity]
        self.assertFalse(entry.get("delivered", False))
        self.assertEqual(entry["telegram_photo_message_id"], 101)
        self.assertNotIn("telegram_message_id", entry)
        self.assertNotIn("telegram_send_pending", entry)
        start = date(2026, 12, 8)
        self.assertEqual(claim(data, start, date(2026, 12, 10), "thu-transfer-decisions"), "partial")
        self.assertEqual(claim(data, start, date(2026, 12, 13), "thu-transfer-decisions"), "uncertain")

    def test_photo_only_does_not_override_an_uncertain_text_request(self):
        self.state.update(telegram_photo_message_id=101, telegram_pending_part="text")
        save_journal(self.path, {self.identity: self.state})
        with self.assertRaisesRegex(ValueError, "Text acceptance is uncertain"):
            self.reconcile(self.identity, **(self.evidence | {"text_id": None}))
        self.assertEqual(load_journal(self.path)[self.identity], self.state)
