"""Sunday's pinned FDR graphic uses the original #1 publisher receipt."""

from datetime import datetime
import sys
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from vortex import bot
from vortex.syndication import DeliveryRejected

MONDAY = datetime(2026, 12, 14, 15, 15, tzinfo=ZoneInfo("America/New_York"))
CRON = "0 15 * * 1"
CAPTION = "FPL VORTEX FDR\n\n#FPL #FPLVortex #PremierLeague"


@pytest.fixture
def lane(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(bot, "ROOT", tmp_path)
    monkeypatch.setattr(bot, "STATE", tmp_path / "state")
    monkeypatch.setattr(bot, "OUTPUT", tmp_path / "output")
    monkeypatch.setattr(bot, "generate", lambda *_: pytest.fail("old fixture guide invoked"))
    monkeypatch.setattr(bot, "render", lambda *_: pytest.fail("second renderer invoked"))
    monkeypatch.setattr("vortex.graphic_numbers.stamp", lambda *_a, **_k: pytest.fail("duplicate stamp"))
    monkeypatch.setattr("vortex.delivery_preflight.assert_dual_destinations", lambda: None)
    monkeypatch.setenv("DUAL_PUBLISH_ENABLED", "true")

    class Telegram:
        def send_shared_document(self, path, caption, title, gw):
            assert path.read_bytes() == b"same-pinned-png"
            assert caption == CAPTION and gw == 16
            events.append("telegram")
            return 100

    class Discord:
        def send(self, post):
            assert post.identity == "2026-12-14:elite"
            assert post.title == "ALL COMPETITIONS INTELLIGENCE"
            assert post.telegram_document
            assert post.caption == CAPTION
            assert post.image.read_bytes() == b"same-pinned-png"
            events.append("discord")
            if events.count("discord") == 1:
                raise DeliveryRejected("confirmed mock rejection")
            return "200"

    def pinned(path, *, preview):
        events.append("preview" if preview else "generate")
        path.write_bytes(b"same-pinned-png")
        return CAPTION

    def caption_from_png(path):
        assert path.read_bytes() == b"same-pinned-png"
        return CAPTION

    monkeypatch.setattr(bot, "TelegramClient", Telegram)
    monkeypatch.setattr(bot, "DiscordWebhookClient", Discord)
    monkeypatch.setitem(sys.modules, "vortex.sunday_fdr",
                        SimpleNamespace(TITLE="ALL COMPETITIONS INTELLIGENCE",
                                        generate=pinned, caption_from_png=caption_from_png))
    return events, SimpleNamespace(gameweek=lambda: 16)


def test_partial_delivery_reuses_the_same_image_and_never_resends_telegram(lane):
    events, snapshot = lane
    receipt = bot.STATE / "deliveries.json"
    key = "2026-12-14:elite"
    assert bot.run("auto", CRON, snapshot=snapshot, now=MONDAY, audit={}) == 1
    first = bot.read_state(receipt)[key]
    assert first["delivered"] and not first.get("discord_delivered")
    assert bot.run("auto", CRON, snapshot=snapshot, now=MONDAY, audit={}) == 0
    final = bot.read_state(receipt)[key]
    assert final["telegram_message_id"] == 100 and final["discord_message_id"] == "200"
    assert events == ["generate", "telegram", "discord", "discord"]
    assert bot.run("auto", CRON, snapshot=snapshot, now=MONDAY, audit={}) == 0
    assert events == ["generate", "telegram", "discord", "discord"]


def test_partial_delivery_without_original_image_fails_closed(lane):
    events, snapshot = lane
    bot.write_state(bot.STATE / "deliveries.json", {"2026-12-14:elite": {"delivered": True}})
    audit = {}
    assert bot.run("auto", CRON, snapshot=snapshot, now=MONDAY, audit=audit) == 1
    assert "Original All Competitions FDR image missing" in audit["error"]
    assert events == []


def test_preview_writes_a_local_file_and_never_creates_a_transport(lane, monkeypatch):
    events, snapshot = lane
    monkeypatch.setattr(bot, "TelegramClient", lambda: pytest.fail("preview instantiated Telegram"))
    assert bot.run("preview-elite", snapshot=snapshot, now=MONDAY, audit={}) == 0
    assert events == ["preview"]
    assert (bot.OUTPUT / "2026-12-14-sunday-fdr-preview.png").is_file()


def test_dual_configuration_cannot_silently_downgrade_fdr(lane, monkeypatch):
    events, snapshot = lane
    def unavailable():
        raise RuntimeError("test preflight")
    monkeypatch.setattr("vortex.delivery_preflight.assert_dual_destinations", unavailable)
    audit = {}
    assert bot.run("auto", CRON, snapshot=snapshot, now=MONDAY, audit=audit) == 1
    assert "requires verified Telegram and Discord" in audit["error"]
    assert events == []


def test_old_generic_builder_cannot_publish_legacy_fixture_guide():
    from vortex.content import generate
    with pytest.raises(ValueError, match="Sunday FDR renderer"):
        generate("elite", None, MONDAY, {})
