from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from vortex.autonomous_schedule import SERIES, catchup_slots, publication_key, weekly_analysis_slot
from vortex.odds_model import predicted_probabilities


def test_weekday_series_retires_day_one_without_changing_other_receipt_keys():
    from vortex.autonomous_schedule import ET, retryable
    state = {}
    start = datetime(2026, 11, 16, 12, 30, tzinfo=ET)  # Monday
    snap = SimpleNamespace(events=[{'id': 10, 'finished': True, 'deadline_time': '2026-11-11T00:00:00Z'}],
                           fixtures=[])
    assert weekly_analysis_slot(snap, start-timedelta(seconds=1), state) is None
    assert SERIES not in catchup_slots(start, {}, 11, limit=None)
    assert weekly_analysis_slot(snap, start, state) is None
    slots = [weekly_analysis_slot(snap, start+timedelta(days=i), state) for i in range(1, 7)]
    assert [s.series_day for s in slots] == list(range(2, 8))
    assert [publication_key(s, start, 11, "2026-27") for s in slots] == [
        f"2026-27:GW10:task2:weekly-analysis:day{i}" for i in range(2, 8)
    ]


def test_migration_finishes_existing_series_before_using_weekdays():
    from vortex.autonomous_schedule import ET, SERIES_STATE
    start = datetime(2026, 11, 24, 12, 30, tzinfo=ET)  # Tuesday
    state = {SERIES_STATE: {'season': '2026-27', 'gw': 10, 'start': start.date().isoformat()}}
    snap = SimpleNamespace(events=[
        {'id': 10, 'finished': True, 'deadline_time': '2026-11-11T00:00:00Z'},
        {'id': 11, 'finished': True, 'deadline_time': '2026-11-21T00:00:00Z'}], fixtures=[])
    assert weekly_analysis_slot(snap, start, state) is None
    for i in range(1, 7):
        now = start + timedelta(days=i)
        slot = weekly_analysis_slot(snap, now, state)
        assert (slot.series_day, slot.series_gw) == (i+1, 10)
        assert publication_key(slot, now, 12, '2026-27') == f'2026-27:GW10:task2:weekly-analysis:day{i+1}'
    slot = weekly_analysis_slot(snap, start+timedelta(days=7), state)
    assert (slot.series_day, slot.series_gw) == (2, 11)


def test_regular_and_dynamic_catalogue_are_disjoint_and_complete():
    from vortex.autonomous_schedule import schedule_catalogue, SPECIAL_EDITIONS
    from vortex.graphic_numbers import ACTIVE_CATALOG, RESERVED_CATALOG, PRESS_REPORT_KEY
    regular, dynamic = schedule_catalogue()
    assert len(regular) == 40 and len(dynamic) == 8
    assert set(dynamic) == set(SPECIAL_EDITIONS) | {PRESS_REPORT_KEY, 'price-prediction'}
    assert not set(regular) & set(dynamic)
    assert set(regular) | set(dynamic) == set(ACTIVE_CATALOG)
    assert not (set(regular) | set(dynamic)) & RESERVED_CATALOG
    assert 'weekly-analysis' not in regular
    assert all(f'weekly-analysis-{day}' in regular for day in range(2, 8))


def test_goal_at_final_whistle_turns_a_draw_into_a_win():
    assert predicted_probabilities(0, 0, goal_offset=0)[:3] == (0, 1, 0)
    assert predicted_probabilities(0, 0, goal_offset=1)[:3] == (1, 0, 0)
