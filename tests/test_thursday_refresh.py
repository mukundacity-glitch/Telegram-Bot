from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from vortex import schedule, wednesday_delivery as delivery
from vortex.graphic_numbers import updated_label
from vortex.migrated_reports import gap_available
from vortex.thursday_slots import THURSDAY_SLOTS, replaced_legacy_edition

THU = datetime(2026,12,10,13,tzinfo=schedule.TIMEZONE)


def test_five_thursday_slots_no_old_standins_and_stable_labels(monkeypatch):
    monkeypatch.setenv("FPL_THURSDAY_REFRESHED","true")
    assert schedule.legacy_slots(THU)=={key:(hour,minute) for key,(_,hour,minute) in THURSDAY_SLOTS.items()}
    assert "sell" in schedule.legacy_slots(THU+timedelta(days=1))
    assert [updated_label(key) for key in THURSDAY_SLOTS]==["18/32","19/32","20/32","21/32","22/32"]
    assert delivery.PORTRAIT_EDITION=="thu-ball-box"
    assert not gap_available({},THU)
    for key in THURSDAY_SLOTS:
        with pytest.raises(ValueError,match="due queue"):
            schedule.resolve_slot(key,None,THU)
    assert schedule.resolve_slot("auto","0 13 * * 4",THU)=="thu-goalkeepers"
    assert schedule.resolve_slot("auto","0 17 * * 4",THU.replace(hour=17))=="thu-injuries"
    assert schedule.resolve_slot("auto","0 21 * * 4",THU.replace(hour=21))=="thu-transfer-decisions"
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


def test_thursday_injury_board_preserves_the_official_evening_price_warning(monkeypatch):
    from vortex import daily_price_schedule
    from vortex.telegram_spacing import DeliveryDeferred
    monkeypatch.setenv("FPL_THURSDAY_REFRESHED","true")
    monkeypatch.setenv("FPL_NEW_DAILY_PRICES_ENABLED","true")
    tick=THU.replace(hour=17,minute=18)
    prepare=THU.replace(hour=17,minute=50)
    deadline=THU+timedelta(days=2)
    snapshot=SimpleNamespace(fetched_at=tick,gameweek=lambda:15,
        events=[{"id":15,"deadline_time":deadline.isoformat()}])
    monkeypatch.setattr(daily_price_schedule,"phase",lambda *_:("reserve",prepare))
    with pytest.raises(DeliveryDeferred) as exc:
        delivery.check(tick,snapshot,"thu-injuries")
    assert exc.value.until==THU.replace(hour=18, minute=45)
    monkeypatch.setattr(daily_price_schedule,"phase",lambda *_:None)
    assert delivery.check(tick,snapshot,"thu-injuries")==deadline
