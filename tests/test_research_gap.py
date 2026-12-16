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


def test_exclusive_publication_preserves_other_due_jobs():
    from vortex.autonomous_schedule import ET, Slot
    from vortex.scheduled_dispatch import exclusive_cutover_jobs
    post = datetime(2026, 11, 27, 11, 30, tzinfo=ET)
    grid = (post, 'editorial', 'grid', Slot('task2', 'saturday-fdr-grid', 20, 0))
    legacy = (post, 'legacy', 'legacy', ('elite', 'cron'))
    idle_news = (post, 'news', 'news', True)
    assert exclusive_cutover_jobs([grid, idle_news], post) == [grid]
    assert exclusive_cutover_jobs([grid, legacy], post) == [grid, legacy]
    from vortex.scheduled_dispatch import dispatch_priority
    assert sorted([legacy, grid], key=lambda job: dispatch_priority(job, post))[0] == grid
    assert exclusive_cutover_jobs([idle_news], post, research_due=True) == []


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
