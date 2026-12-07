from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from vortex import schedule, wednesday_delivery as delivery
from vortex.graphic_numbers import updated_label
from vortex.migrated_reports import gap_available
from vortex.thursday_slots import THURSDAY_SLOTS, replaced_legacy_edition

THU = datetime(2026,12,10,13,tzinfo=schedule.TIMEZONE)


def test_three_thursday_slots_no_old_standins_and_stable_labels(monkeypatch):
    monkeypatch.setenv("FPL_THURSDAY_REFRESHED","true")
    assert schedule.legacy_slots(THU)=={key:(hour,minute) for key,(_,hour,minute) in THURSDAY_SLOTS.items()}
    assert "sell" in schedule.legacy_slots(THU+timedelta(days=1))
    assert [updated_label(key) for key in THURSDAY_SLOTS]==["#18","#19","#20"]
    assert delivery.PORTRAIT_EDITION=="thu-ball-box"
    assert not gap_available({},THU)
    for key in THURSDAY_SLOTS:
        with pytest.raises(ValueError,match="due queue"):
            schedule.resolve_slot(key,None,THU)
    assert schedule.resolve_slot("auto","0 13 * * 4",THU)=="thu-goalkeepers"
    with pytest.raises(ValueError,match="not active"):
        schedule.resolve_slot("auto","0 13 * * 4",THU+timedelta(days=1))


def test_only_exact_legacy_thursday_topics_are_replaced(monkeypatch):
    def slot(edition, day=None):
        return SimpleNamespace(edition=edition,series_day=day)
    assert not replaced_legacy_edition(slot("bonus-magnets"),THU)
    monkeypatch.setenv("FPL_THURSDAY_REFRESHED","true")
    assert replaced_legacy_edition(slot("bonus-magnets"),THU)
    assert replaced_legacy_edition(slot("weekly-analysis",7),THU)
    assert replaced_legacy_edition(slot("scouting-rotation"),THU+timedelta(days=2))
    assert not replaced_legacy_edition(slot("scouting-rotation"),THU+timedelta(days=1))
    assert not replaced_legacy_edition(slot("weekly-analysis",6),THU)
    assert not replaced_legacy_edition(slot("value-board"),THU)
