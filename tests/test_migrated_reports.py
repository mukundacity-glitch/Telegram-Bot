from datetime import datetime, timedelta, timezone
import hashlib

import pytest
from PIL import Image
from vortex import migrated_reports as m


def test_existing_queue_has_priority(monkeypatch):
    now = datetime(2026, 12, 2, 17, tzinfo=timezone.utc)
    monkeypatch.setattr(m, "blocked_until", lambda now: None)
    report = {"queue_enumerated": True, "posts_due": 0, "status": "no-new-verified-content",
              "at": now.isoformat(), "next_due": {"trigger": (now + timedelta(hours=1)).isoformat()}}
    assert m.gap_available(report, now)
    assert not m.gap_available({**report, "posts_due": 1}, now)
    assert not m.gap_available({**report, "next_due": {"trigger": (now + timedelta(minutes=40)).isoformat()}}, now)
    monkeypatch.setattr(m, "blocked_until", lambda now: now + timedelta(minutes=5))
    assert not m.gap_available(report, now)


def test_verified_graphic_and_caption(tmp_path):
    image = tmp_path / "report.png"
    Image.new("RGB", (1920, 1080)).save(image)
    caption = tmp_path / "caption.txt"
    caption.write_text("FPL report #FPL")
    row = {"hashes": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (image, caption)}}
    assert m.verified_files(tmp_path, row) == ([image], "FPL report #FPL")
    caption.write_text("Modified")
    with pytest.raises(ValueError):
        m.verified_files(tmp_path, row)


def test_not_enabled_does_not_send(monkeypatch):
    monkeypatch.delenv("FPL_MIGRATED_REPORTS_ENABLED", raising=False)
    assert m.run() == 0
