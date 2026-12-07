from datetime import datetime
from types import SimpleNamespace

from PIL import Image, ImageChops

from vortex.publishing_window import ZONE
from vortex.sunday_position_render import MASTER, SIZE, edition, image_receipt, render_position_watch
from vortex.syndication import NewsPost, publish_shared
from vortex.telegram import TelegramClient


def mock_board():
    groups = []
    n = 0
    match = SimpleNamespace(opponent="ARS", venue="A", fdr=3)
    for position, count in (("MID", 4), ("DEF", 4), ("GK", 2), ("FWD", 3)):
        picks = []
        for _ in range(count):
            n += 1
            picks.append(SimpleNamespace(player_id=n, name=f"Player {n}",
                team="BRE", team_code=94, photo_code=n, price="£5.5m", ownership=7.2, form=4.2, recent_minutes=(90, 76, 90),
                recent_points=19, metric_label="xGI", metric_value=1.21, fixtures=(match,)))
        groups.append(SimpleNamespace(position=position, title=position, players=picks))
    return SimpleNamespace(gw=15, through_gw=14, data_at=datetime(2026, 12, 13, 10, tzinfo=ZONE),
                           sections=tuple(groups), caption="Verified Position Watch #FPL")


def test_native_8k_keeps_actual_template_logos_footer_and_number(tmp_path):
    target = tmp_path / "position.png"
    report = mock_board()
    official_stub = SimpleNamespace(get=lambda *_: (
        Image.new("RGBA", (80, 100), "#c6a614"), Image.new("RGBA", (50, 50), "#ff5232")))
    render_position_watch(report, target, day="2026-12-13", media=official_stub)
    assert image_receipt(target, "2026-12-13") == (15, report.caption)
    with Image.open(MASTER) as base, Image.open(target) as output:
        expected = base.convert("RGB").resize(SIZE, Image.Resampling.LANCZOS)
        assert output.size == SIZE
        assert output.info["vortex_graphic_number"] == edition()
        # New heading only touches the middle, never either provisioned logo.
        for box in ((0, 0, 1800, 430), (5850, 0, 7680, 430), (0, 3900, 7680, 4320)):
            assert ImageChops.difference(expected.crop(box), output.crop(box)).getbbox() is None


def test_telegram_uses_a_document_and_discord_gets_same_original(tmp_path, monkeypatch):
    target = tmp_path / "position.png"
    with Image.effect_noise((64, 64), 80) as image:
        image.save(target)
    file_bytes = target.read_bytes()
    calls = []

    class FakeTelegram:
        def send_shared_document(self, path, caption, title, gw):
            assert path.read_bytes() == file_bytes
            calls.append("telegram document")
            return 31

        def send_png(self, *_):
            raise AssertionError("full-res file must not go through sendPhoto")

    class FakeDiscord:
        def send(self, post):
            assert post.image.read_bytes() == file_bytes
            calls.append("discord attachment")
            return "32"

    post = NewsPost("sunday", "Position Watch", "Official #FPL", 15, target, telegram_document=True)
    result = publish_shared(post, tmp_path / "receipts.json", FakeTelegram(), FakeDiscord(), send_discord=True)
    assert result["delivered"] and result["discord_delivered"]
    assert calls == ["telegram document", "discord attachment"]
    publish_shared(post, tmp_path / "receipts.json", FakeTelegram(), FakeDiscord(), send_discord=True)
    assert len(calls) == 2

    def inspect(method, data, files=None):
        assert method == "sendDocument" and files["document"][1].read() == file_bytes
        assert data["disable_content_type_detection"] is True
        return {"result": {"message_id": 123, "document": {"file_id": "offline"}}}

    client = TelegramClient(token="fake", chat_id="fake")
    monkeypatch.setattr(client, "_post", inspect)
    assert client.send_shared_document(target, post.caption, post.title, post.gameweek) == 123
