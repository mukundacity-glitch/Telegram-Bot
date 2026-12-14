from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image, PngImagePlugin

from vortex import sunday_fdr as fdr
from vortex.graphic_numbers import updated_label
from vortex.publishing_window import ZONE


def test_caption_uses_active_gameweek_span_and_three_tags():
    assert fdr.number() == updated_label("elite")
    assert "GW15–22" in fdr.caption([15, 22])
    assert fdr._valid_caption(fdr.caption([15]))
    assert not fdr._valid_caption(fdr.caption([15]) + " #another")
    with pytest.raises(ValueError, match="No active"):
        fdr.caption([])


def test_available_only_sunday_from_six(monkeypatch):
    monkeypatch.setattr("vortex.bot.read_state", lambda _: {})
    assert not fdr.needs_runtime(datetime(2026, 12, 14, 14, 59, tzinfo=ZONE))
    assert fdr.needs_runtime(datetime(2026, 12, 14, 15, tzinfo=ZONE))
    assert not fdr.needs_runtime(datetime(2026, 12, 13, 15, tzinfo=ZONE))


def test_partial_does_not_need_to_render_a_different_photo(tmp_path: Path):
    path = tmp_path / "calendar.png"
    with Image.new("RGB", fdr.SIZE, "navy") as image:
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("vortex_caption", fdr.caption([15]))
        metadata.add_text("vortex_graphic_number", fdr.number())
        image.save(path, pnginfo=metadata)
    assert fdr.caption_from_png(path) == fdr.caption([15])
    with Image.new("RGB", (360, 540), "navy") as replaced:
        replaced.save(path)
    with pytest.raises(ValueError, match="Invalid"):
        fdr.caption_from_png(path)


def test_live_runtime_preflight_matches_early_dispatch(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from vortex import bot, fpl, fixture_dispatch, queue_retry, telegram_spacing
    now = datetime(2026, 12, 14, 7, 51, tzinfo=ZONE)
    source = SimpleNamespace(fetched_at=now)
    monkeypatch.setenv("FPL_FIXTURE_LIVE", "true")
    monkeypatch.setattr(bot, "STATE", tmp_path)
    monkeypatch.setattr(bot, "read_state", lambda _: {})
    monkeypatch.setattr(fpl, "collect_snapshot", lambda: source)
    monkeypatch.setattr(queue_retry, "retry_source", lambda collect: collect())
    monkeypatch.setattr(telegram_spacing, "blocked_until", lambda _: None)
    def choose(snapshot, at, state, *, checks, advance=False):
        assert snapshot is source and at == now
        return ((0, now, 1, "elite", now), [], None) if advance else (None, [], None)
    monkeypatch.setattr(fixture_dispatch, "select", choose)
    assert fdr.needs_runtime(now)
