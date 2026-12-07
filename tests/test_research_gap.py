from datetime import datetime, timedelta, timezone
import pytest
from vortex.research_gap import verified_gap

NOW = datetime(2026, 11, 27, 18, tzinfo=timezone.utc)

@pytest.mark.parametrize("elapsed, expected", [(179, False), (180, True), (181, True), (-1, False)])
def test_minimum_elapsed_research_gap(elapsed, expected):
    assert verified_gap((NOW - timedelta(minutes=elapsed)).isoformat(), NOW) is expected

@pytest.mark.parametrize("stamp", [None, "", "invalid", "2026-11-27T14:00:00"])
def test_invalid_research_evidence_fails_closed(stamp):
    assert not verified_gap(stamp, NOW)


def test_radar_gap_requires_same_finalized_gw_and_actual_three_hours():
    from types import SimpleNamespace
    from vortex.autonomous_schedule import ET, Slot, RADAR_RESEARCH_STATE, radar_research_valid, season_id
    now = datetime(2026, 11, 27, 11, 30, tzinfo=ET)
    snapshot = SimpleNamespace(events=[])
    slot = Slot('task1', 'player-radar-comparison', 11, 30, series_gw=11)
    row = {'date': now.date().isoformat(), 'season': season_id(snapshot, now),
           'completed_gw': 11, 'checked_at': (now-timedelta(hours=3)).isoformat()}
    state = {RADAR_RESEARCH_STATE: row}
    assert radar_research_valid(state, slot, snapshot, now)
    row['checked_at'] = (now-timedelta(minutes=179)).isoformat()
    assert not radar_research_valid(state, slot, snapshot, now)
    row['checked_at'] = (now-timedelta(hours=3)).isoformat()
    row['completed_gw'] = 10
    assert not radar_research_valid(state, slot, snapshot, now)


def test_exclusive_publication_preserves_other_due_jobs():
    from vortex.autonomous_schedule import ET, Slot
    from vortex.scheduled_dispatch import exclusive_cutover_jobs
    post = datetime(2026, 11, 27, 11, 30, tzinfo=ET)
    radar = (post, 'editorial', 'radar', Slot('task1', 'player-radar-comparison', 11, 30))
    legacy = (post, 'legacy', 'legacy', ('elite', 'cron'))
    idle_news = (post, 'news', 'news', True)
    assert exclusive_cutover_jobs([radar, idle_news], post) == [radar]
    assert exclusive_cutover_jobs([radar, legacy], post) == [radar, legacy]
    from vortex.scheduled_dispatch import dispatch_priority
    assert sorted([legacy, radar], key=lambda job: dispatch_priority(job, post))[0] == radar
    assert exclusive_cutover_jobs([idle_news], post, research_due=True) == []
    from vortex.autonomous_schedule import radar_post_due
    assert radar_post_due(post)
    assert not radar_post_due(post + timedelta(minutes=30))


def test_weekly_rotation_cannot_displace_another_due_job():
    from vortex.autonomous_schedule import ET
    from vortex.scheduled_dispatch import exclusive_cutover_jobs
    post = datetime(2026, 11, 27, 20, 0, tzinfo=ET)
    rotation = (post, 'news', 'rotation', True)
    legacy = (post, 'legacy', 'legacy', ('sell', 'cron'))
    assert exclusive_cutover_jobs([rotation], post) == [rotation]
    assert exclusive_cutover_jobs([rotation, legacy], post) == [rotation, legacy]
    from vortex.scheduled_dispatch import dispatch_priority
    assert sorted([legacy, rotation], key=lambda job: dispatch_priority(job, post))[0] == rotation
