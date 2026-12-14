from datetime import datetime, timedelta, timezone

import pytest

from vortex.publishing_window import before_cutoff, active_cutoff, assert_allowed, QuietHour


def test_nested_renderer_cannot_extend_dispatch_deadline(monkeypatch):
    monkeypatch.delenv("FPL_PUBLISH_WINDOW_ENFORCED", raising=False)
    cutoff = datetime(2026,12,18,18,tzinfo=timezone.utc)
    assert active_cutoff() is None
    with before_cutoff(cutoff):
        with before_cutoff(cutoff + timedelta(hours=1)):
            assert active_cutoff() == cutoff
            with pytest.raises(QuietHour):
                assert_allowed(cutoff)
        with before_cutoff(None):
            assert active_cutoff() == cutoff
        with before_cutoff(cutoff - timedelta(minutes=15)):
            assert active_cutoff() == cutoff - timedelta(minutes=15)
            with pytest.raises(QuietHour):
                assert_allowed(cutoff - timedelta(minutes=15))
        assert active_cutoff() == cutoff
    assert active_cutoff() is None
