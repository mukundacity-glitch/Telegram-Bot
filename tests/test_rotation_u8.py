import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from vortex.rotation_planner import RotationPlan
from vortex.rotation_u8 import render_rotation_8k


class RotationU8(unittest.TestCase):
    def plan(self):
        weeks = tuple(range(15,24))
        matches = ((), (dict(opponent="FUL",venue="H",fdr=2),dict(opponent="ARS",venue="A",fdr=5)))+(
            (dict(opponent="LEE",venue="H",fdr=1),),)*7
        clubs = tuple(dict(code=index,name=f"Club {index}", options=5, min_price=4.1, fixtures=matches)
                      for index in range(4))
        return RotationPlan("test","test","test",15,weeks,clubs)

    def test_double_blank_full_resolution_number(self):
        with tempfile.TemporaryDirectory() as tmp, patch(
            "vortex.rotation_u8._media",return_value=Image.new("RGBA",(64,64),"red")
        ):
            path = render_rotation_8k(self.plan(),Path(tmp)/"r.png",session=object())
            with Image.open(path) as im:
                self.assertEqual(im.size,(7680,4320))
                self.assertEqual(im.info["vortex_graphic_number"],"13/32")
                self.assertNotEqual(im.getpixel((1100,1370)),im.getpixel((1750,1370)))
                self.assertNotEqual(im.getpixel((1100,1370)),im.getpixel((1100,1110)))
            with Image.open(path) as im:
                im.verify()

    def test_hold_if_required_crest_missing(self):
        with tempfile.TemporaryDirectory() as tmp, patch("vortex.rotation_u8._media",return_value=None):
            path = Path(tmp)/"r.png"
            with self.assertRaisesRegex(ValueError,"crest"):
                render_rotation_8k(self.plan(),path,session=object())
            self.assertFalse(path.exists())


def test_wednesday_rotation_rebooks_only_for_observed_protected_collision(monkeypatch, tmp_path):
    import json
    from datetime import datetime, timedelta
    from vortex import unified_runner
    p=tmp_path/"deadline_reservations.json"
    monkeypatch.setattr(unified_runner, "DEADLINE_RESERVATIONS", p)
    target=datetime(2026,12,9,13,tzinfo=unified_runner.ET)
    assert unified_runner.rotation_due(target)
    assert not unified_runner.rotation_due(target+timedelta(minutes=40))
    p.write_text(json.dumps({"2026-12-09":[{"start":(target-timedelta(minutes=5)).isoformat(),
                                           "end":(target+timedelta(minutes=64)).isoformat()}]}))
    assert unified_runner.rotation_due(target+timedelta(minutes=65))
    assert not unified_runner.rotation_due(target+timedelta(days=1))
    assert not unified_runner.rotation_due(target-timedelta(minutes=1))
