from datetime import datetime, timezone, timedelta
from pathlib import Path

import pytest
from PIL import Image, ImageChops

from vortex import press_roundup_board as board
from vortex.brand_footer import MASTER, approved_social_footer
from vortex.telegram import TelegramClient

NOW = datetime(2026, 12, 11, 17, tzinfo=timezone.utc)
DAY = {"gw": 15, "data_at": NOW, "deadline": NOW + timedelta(hours=16)}
NAMES = {"1": "Arsenal", "2": "Chelsea", "3": "Everton", "4": "Liverpool"}


def fact(news, stamp=NOW, url="https://www.premierleague.com/en/news/1"):
    return {"news": news, "published": stamp.isoformat(), "url": url}


FACTS = {
    "1": fact("The manager reported no new injuries and confirmed he is available."),
    "2": fact("A late fitness test will determine whether the player is available."),
    "3": fact("A new injury is being assessed.", NOW + timedelta(minutes=1)),
    "4": fact("Not a verified link.", url="file:///etc/passwd"),
}


def test_watch_group_does_not_turn_qualified_source_into_a_ruling():
    general, watch = board.sections(DAY, NAMES, FACTS)
    assert [r[0] for r in general] == ["1"]
    assert [r[0] for r in watch] == ["2"]
    assert watch[0][1] == FACTS["2"]["news"]


def test_8k_render_preserves_approved_corner_logos_and_footer(tmp_path):
    assets = Image.new("RGBA",(30,30),"#ffd267")
    output = board.render(tmp_path/"board.png", DAY, NAMES, FACTS, teams={},
                          crest_fetch=lambda _: assets, portrait_fetch=lambda _: None)
    with Image.open(output) as img, Image.open(MASTER) as orig:
        assert img.size == (7680,4320)
        assert img.info["vortex_gameweek"] == "15"
        assert not ImageChops.difference(img.crop((0,0,1000,380)),
                    orig.convert("RGB").resize(img.size, Image.Resampling.LANCZOS).crop((0,0,1000,380))).getbbox()
        strip = Image.new("RGB", img.size)
        approved_social_footer(strip)
        assert not ImageChops.difference(img.crop((0,4200,7680,4320)),strip.crop((0,4200,7680,4320))).getbbox()


def test_empty_or_stale_evidence_never_exports(tmp_path):
    path = tmp_path / "press.png"
    with pytest.raises(ValueError, match="No current verifiable"):
        board.render(path, DAY, NAMES, {"3": FACTS["3"]}, teams={})
    assert not path.exists()


def test_telegram_preserves_press_entities_and_edits_same_document(tmp_path, monkeypatch):
    telegram=TelegramClient(token="test",chat_id="42")
    path=tmp_path / "document.png"
    path.write_bytes(b"x" * 1000)
    calls=[]
    monkeypatch.setattr(telegram,"_post", lambda method,data,files: (
        calls.append((method,data)) or {"result":{"message_id":51,"document":{}}}))
    caption="a\nb\nc\nd\ne"
    entities=[{"type":"text_link","offset":0,"length":1,"url":"https://www.premierleague.com"}]
    assert telegram.send_shared_document(path,caption,"Press",15,entities=entities)==51
    assert telegram.edit_shared_png(path,caption,51,entities=entities,document=True)==51
    import json
    assert json.loads(calls[0][1]["caption_entities"]) == entities
    assert json.loads(calls[1][1]["media"])["type"] == "document"
    assert calls[1][1]["message_id"] == 51


def test_fixture_pills_use_official_schedule_with_home_away():
    fixtures = [{"event": 15, "kickoff_time": "2026-12-12T15:00:00Z", "team_h": 1, "team_a": 2},
                {"event": 16, "kickoff_time": "2026-12-19T15:00:00Z", "team_h": 3, "team_a": 1},
                {"event": 17, "kickoff_time": None, "team_h": 1, "team_a": 4}]
    assert board.fixture_chips({**DAY, "fixtures": fixtures}, 1,
                               {2: {"short_name": "CHE"}, 3: {"short_name": "EVE"}}) == ["CHE (H)", "EVE (A)"]
