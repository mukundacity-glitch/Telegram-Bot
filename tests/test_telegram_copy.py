
from vortex.daily_price_publisher import _caption, _telegram_copy
from vortex.telegram import TelegramClient
from vortex.telegram_copy import LIMIT, character_count, fit_copy


def test_short_copy_passes_through_exactly():
    text = "12/32 | Up next 📈\n\nhttps://x.com/FPLVORTEXM\n#FPL"
    assert fit_copy(text) == text
    assert fit_copy("a" * 280) == "a" * 280


def test_long_copy_keeps_the_number_intact_link_and_tags():
    text = (
        "18/32 | Four clubs are worth watching. "
        + "Check the graphic for all the details and fixture context. " * 12
        + "\n\nFollow https://x.com/FPLVORTEXM for more.\n#FPL #FPLCommunity #FantasyPremierLeague"
    )
    result = fit_copy(text)
    assert character_count(result) <= LIMIT
    assert result.startswith("18/32 | Four clubs are worth watching.")
    assert result.endswith("https://x.com/FPLVORTEXM\n#FPL #FPLCommunity #FantasyPremierLeague")
    assert "Follow" not in result


def test_emoji_and_unbroken_tokens_cannot_bypass_the_limit():
    for body in ("📈 " * 150, "a" * 800):
        result = fit_copy("12/32 " + body + "\n#FPL")
        assert character_count(result) <= LIMIT
        assert result.startswith("12/32")
        assert result.endswith("#FPL")


def test_price_editions_have_short_preferred_copy_and_unchanged_source():
    payload = dict(update_at="2026-12-08T00:00:00Z", source_updated_at="2026-12-07T22:35:00Z",
                   rises=[dict(name="Player A",price_tenths=50,to_tenths=50)] * 10,
                   falls=[dict(name="Player B",price_tenths=60,to_tenths=60)] * 10)
    for kind, heading in [("warning", "FPL PRICE WATCH"), ("confirmed", "FPL PRICE CHANGES | LAST 24H")]:
        copy = _telegram_copy(kind, payload)
        assert character_count(copy) <= LIMIT and copy.startswith(heading)
        assert copy.count("#") == 3 and "https://" not in copy
        assert copy == _caption(kind, payload)
    warning = _telegram_copy("warning", payload)
    assert "10 rise, 10 fall candidates" in warning
    assert "threshold progress is not probability" in warning
    assert "10 rises, 10 falls confirmed" in _telegram_copy("confirmed", payload)


def test_outbound_text_is_one_limited_message_without_link_preview(monkeypatch):
    bot = TelegramClient("test", "sandbox")
    calls = []
    def send(method, payload):
        calls.append((method, payload))
        return {"result": {"message_id": 99, "text": payload["text"]}}
    monkeypatch.setattr(bot, "_request", send)
    assert bot.send_board_copy("4/32 " + "readable text 📈 " * 40 + "\n#FPL") == 99
    assert len(calls) == 1
    assert calls[0][0] == "sendMessage"
    assert character_count(calls[0][1]["text"]) <= LIMIT
    assert '"is_disabled": true' in calls[0][1]["link_preview_options"]
