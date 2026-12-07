from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image, PngImagePlugin

from vortex import sunday_fdr as fdr
from vortex.graphic_numbers import graphic_label
from vortex.publishing_window import ZONE


def test_caption_uses_active_gameweek_span_and_three_tags():
    assert fdr.number() == graphic_label("elite")
    assert "GW15–22" in fdr.caption([15, 22])
    assert fdr._valid_caption(fdr.caption([15]))
    assert not fdr._valid_caption(fdr.caption([15]) + " #another")
    with pytest.raises(ValueError, match="No active"):
        fdr.caption([])


def test_available_only_sunday_from_six(monkeypatch):
    monkeypatch.setattr("vortex.bot.read_state", lambda _: {})
    assert not fdr.needs_runtime(datetime(2026, 12, 13, 5, 59, tzinfo=ZONE))
    assert fdr.needs_runtime(datetime(2026, 12, 13, 6, tzinfo=ZONE))
    assert not fdr.needs_runtime(datetime(2026, 12, 14, 6, tzinfo=ZONE))


def test_partial_does_not_need_to_render_a_different_photo(tmp_path: Path):
    path = tmp_path / "calendar.png"
    with Image.new("RGB", (4800, 2700), "navy") as image:
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("vortex_caption", fdr.caption([15]))
        metadata.add_text("vortex_graphic_number", fdr.number())
        image.save(path, pnginfo=metadata)
    assert fdr.caption_from_png(path) == fdr.caption([15])
    with Image.new("RGB", (360, 540), "navy") as replaced:
        replaced.save(path)
    with pytest.raises(ValueError, match="Invalid"):
        fdr.caption_from_png(path)
