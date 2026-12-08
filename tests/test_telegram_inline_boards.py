from dataclasses import replace
from io import BytesIO

import pytest
from PIL import Image

from vortex.syndication import NewsPost, load_journal, publish_shared
from vortex.telegram import TelegramClient, TelegramDeliveryError


def board(tmp_path):
    path = tmp_path / "master.png"
    Image.new("RGB", (6000, 3200), "navy").save(path)
    return NewsPost("board", "Title", "14/32 • Full text\n\n#FPL", 15, path,
                    telegram_document=True)


class Discord:
    calls = 0

    def send(self, post):
        self.calls += 1
        return "300"


def test_native_photo_and_copy_are_separate_and_keep_original(tmp_path, monkeypatch):
    news = board(tmp_path)
    calls = []
    bot = TelegramClient("mock", "chat")
    def request(method, data, files=None):
        calls.append((method, data))
        if method == "sendPhoto":
            name, stream, content_type = files["photo"]
            assert name == "master.jpg" and content_type == "image/jpeg"
            with Image.open(BytesIO(stream.read())) as photo:
                assert photo.width == 4096 and photo.height + photo.width <= 10000
            assert "caption" not in data
            return {"result": {"message_id": 123, "photo": [{}]}}
        assert method == "sendMessage" and data["text"] == news.caption
        return {"result": {"message_id": 124, "text": news.caption}}
    monkeypatch.setattr(bot, "_request", request)
    monkeypatch.setattr("vortex.telegram_spacing.enabled", lambda: True)
    monkeypatch.setattr("vortex.telegram_spacing.require_ready", lambda *_: None)
    checkpoints = []
    monkeypatch.setattr("vortex.telegram_spacing.checkpoint", lambda *a: checkpoints.append(a))
    journal = tmp_path / "receipts.json"
    discord = Discord()
    entry = publish_shared(news, journal, bot, discord)
    assert [method for method, _ in calls] == ["sendPhoto", "sendMessage"]
    assert len(checkpoints) == 2  # One publishing slot for the pair.
    assert entry["delivered"] and entry["discord_delivered"]
    assert (entry["telegram_message_id"], entry["telegram_text_message_id"]) == (123, 124)
    assert discord.calls == 1
    publish_shared(news, journal, bot, discord)
    assert len(calls) == 2 and discord.calls == 1
    with Image.open(news.image) as original:
        assert original.size == (6000, 3200)


@pytest.mark.parametrize("uncertain", [False, True])
def test_after_confirmed_photo_retry_only_confirmed_missing_text(tmp_path, monkeypatch, uncertain):
    news = board(tmp_path)
    journal = tmp_path / "receipts.json"
    bot = TelegramClient("mock", "chat")
    media, copies = [], []
    def photo(path):
        media.append(path)
        return 400
    def copy(value):
        assert load_journal(journal)[news.identity]["telegram_photo_message_id"] == 400
        copies.append(value)
        if len(copies) == 1:
            error = TelegramDeliveryError("Telegram text failed")
            error.confirmed_rejection = not uncertain
            error.delivery_uncertain = uncertain
            raise error
        return 401
    monkeypatch.setattr(bot, "send_inline_board", photo)
    monkeypatch.setattr(bot, "send_board_copy", copy)
    with pytest.raises(RuntimeError, match="Partial delivery"):
        publish_shared(news, journal, bot, Discord())
    row = load_journal(journal)[news.identity]
    assert not row.get("delivered") and row["discord_delivered"]
    with pytest.raises(RuntimeError, match="manual reconciliation"):
        publish_shared(replace(news, identity="alias"), journal, bot, Discord())
    if uncertain:
        with pytest.raises(RuntimeError, match="manual reconciliation"):
            publish_shared(news, journal, bot, Discord())
        assert len(copies) == 1
    else:
        assert publish_shared(news, journal, bot, Discord())["telegram_text_message_id"] == 401
        assert len(copies) == 2
    assert len(media) == 1


def test_live_album_sends_inline_pages_then_one_text(tmp_path, monkeypatch):
    from vortex.syndication import publish_album
    news = board(tmp_path)
    bot = TelegramClient("mock", "chat")
    calls = []
    def request(method, data, files=None):
        calls.append(method)
        if method == "sendMediaGroup":
            assert len(files) == 2 and "caption" not in data["media"]
            assert all(value[2] == "image/jpeg" for value in files.values())
            return {"result": [{"message_id": i, "photo": [{}]} for i in (11, 12)]}
        assert method == "sendMessage" and data["text"] == news.caption
        return {"result": {"message_id": 13, "text": news.caption}}
    monkeypatch.setattr(bot, "_request", request)
    rows = publish_album("album", [news.image, news.image], news.caption,
                         tmp_path / "receipts.json", bot, None)
    assert calls == ["sendMediaGroup", "sendMessage"]
    assert [row["telegram_photo_message_id"] for row in rows] == [11, 12]
    assert all(row["delivered"] and row["telegram_text_message_id"] == 13 for row in rows)
