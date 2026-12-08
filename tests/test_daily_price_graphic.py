import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
from vortex.daily_price_graphic import render, SOURCE
from vortex.editorial_inputs import RequiredInput
from vortex.graphic_numbers import updated_label


class DailyPriceGraphic(unittest.TestCase):
    def setUp(self):
        self.snapshot = SimpleNamespace(players=[dict(code=11,id=1,web_name="Test Name",now_cost=46)],
                                        photo_code=lambda p:p["code"], team_code=lambda p:17,
                                        team=lambda p:"Test Club")
        self.payload = dict(source=SOURCE,update_at="2026-12-08T00:00:00+00:00",falls=[])
        self.picture = Image.new("RGBA",(128,128),"#63e5f2")

    def test_both_native_8k(self):
        editions = (
            ("daily-price-warning",dict(id=1,name="Test Name",price_tenths=46,likelihood_band=4,
                                        projected_threshold_progress_percent=104.2)),
            ("daily-price-confirmed",dict(code=11,name="Test Name",from_tenths=45,to_tenths=46)),
        )
        with tempfile.TemporaryDirectory() as tmp:
            for edition,row in editions:
                with self.subTest(edition=edition), patch("vortex.daily_price_graphic._portrait",return_value=None if edition=="daily-price-confirmed" else self.picture), patch("vortex.daily_price_graphic._media",return_value=self.picture):
                    output=Path(tmp)/(edition+".png")
                    self.assertEqual(render(dict(self.payload,edition=edition,rises=[row]),self.snapshot,output,session=object()),output)
                    with Image.open(output) as result:
                        self.assertEqual(result.size,(7680,4320))
                        self.assertEqual(result.format,"PNG")
                        key = "migrated-confirmed-price" if edition.endswith("confirmed") else "price-prediction"
                        self.assertEqual(result.info["vortex_graphic_number"],updated_label(key))
                        result.verify()

    def test_missing_crest_holds(self):
        row = dict(code=11,name="Test Name",from_tenths=45,to_tenths=46)
        with tempfile.TemporaryDirectory() as tmp, patch("vortex.daily_price_graphic._portrait",return_value=self.picture), patch("vortex.daily_price_graphic._media",return_value=None):
            output = Path(tmp)/"must-not-exist.png"
            with self.assertRaises(RequiredInput):
                render(dict(self.payload,edition="daily-price-confirmed",rises=[row]),self.snapshot,output,session=object())
            self.assertFalse(output.exists())


    def test_dated_history_renders_under_current_rows(self):
        self.snapshot.players.append(dict(code=12,id=2,web_name="Older Name",now_cost=51))
        current = dict(code=11,name="Test Name",from_tenths=45,to_tenths=46)
        older = dict(code=12,name="Older Name",from_tenths=50,to_tenths=51,
                     observed_at="2026-12-07T00:00:00+00:00")
        with tempfile.TemporaryDirectory() as tmp, patch("vortex.daily_price_graphic._portrait",return_value=self.picture), patch("vortex.daily_price_graphic._media",return_value=self.picture):
            output=Path(tmp)/"history.png"
            render(dict(self.payload,edition="daily-price-confirmed",rises=[current],older_rises=[older]),self.snapshot,output,session=object())
            with Image.open(output) as result:
                self.assertEqual(result.size,(7680,4320))
                result.verify()
