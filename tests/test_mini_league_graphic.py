import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from vortex.mini_league_graphic import render


class MiniLeagueGraphic(unittest.TestCase):
    def setUp(self):
        self.plan = dict(gameweek=15,checked_at="2026-12-07T20:00:00+00:00",rows=[
            dict(name="Example Defender",photo_code=42,team_name="Example Club",team_code=12,
                 price_tenths=49, ownership=3.2,avg_fdr=2.4,fixture="BOU (H)",
                 concern="The manager may rotate during the busy schedule.",verdict="BUY",
                 why="Buy if you can cover the bench: the next five fixtures are easier."),
            dict(name="Other Defender",photo_code=51,team_name="Other Club",team_code=13,
                 price_tenths=55,ownership=10.3,avg_fdr=3.2,fixture="ARS (A)",
                 concern="Three away fixtures in the next five.",verdict="HOLD",
                 why="Hold if you already own him; keep the free transfer for a clearer upgrade."),
        ])
        self.image = Image.new("RGBA",(96,96),"#3f81ad")

    def test_native_export_has_number(self):
        with tempfile.TemporaryDirectory() as tmp, patch("vortex.mini_league_graphic._official_portrait",return_value=self.image), patch("vortex.mini_league_graphic._media",return_value=self.image):
            path = Path(tmp)/"result.png"
            self.assertEqual(render(self.plan,path,session=object()),path)
            with Image.open(path) as im:
                self.assertEqual(im.size,(7680,4320))
                self.assertEqual(im.info["vortex_graphic_number"],"14/32")
                im.verify()

    def test_missing_headshot_holds(self):
        with tempfile.TemporaryDirectory() as tmp, patch("vortex.mini_league_graphic._official_portrait",return_value=None), patch("vortex.mini_league_graphic._media",return_value=self.image):
            path=Path(tmp)/"missing.png"
            with self.assertRaisesRegex(ValueError,"portrait"):
                render(self.plan,path,session=object())
            self.assertFalse(path.exists())

    def test_non_numeric_fdr_fails(self):
        self.plan["rows"][0]["avg_fdr"]=float("nan")
        with self.assertRaisesRegex(ValueError,"difficulty"):
            render(self.plan,"unused.png",session=object())


def test_buy_hold_preview_uses_clock_after_snapshot_collection(monkeypatch):
    from datetime import datetime, timezone, timedelta
    from types import SimpleNamespace
    from vortex import bot, mini_league_delivery

    captured = []
    def collect():
        snapshot = SimpleNamespace(fetched_at=datetime.now(timezone.utc))
        captured.append(snapshot)
        return snapshot
    def publish(snapshot, now, **kwargs):
        assert snapshot is captured[-1]
        assert timedelta(0) <= now - snapshot.fetched_at <= timedelta(minutes=30)
        assert kwargs["preview"] is True
        assert kwargs["telegram"] is None and kwargs["discord"] is None
        return 0
    monkeypatch.setattr(bot, "collect_snapshot", collect)
    monkeypatch.setattr(mini_league_delivery, "publish", publish)
    monkeypatch.setattr(bot, "read_state", lambda path: {})
    assert bot.run("preview-mini-league-buy-hold") == 0
