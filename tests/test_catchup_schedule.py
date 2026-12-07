"""05:00–04:00 ET time-based catch-up: a late, cancelled or dropped run loses nothing."""
from datetime import datetime, timezone
import pytest

from vortex import autonomous_runner as runner
from vortex.autonomous_schedule import (SLOTS, CATCHUP_CRONS, Slot, catchup_slots,
                                        publication_key, slot_start, eligible_on, MAX_ATTEMPTS)
from test_autonomous_engine import world  # noqa: F401  (shared synthetic FPL snapshot)

EARLY_AFTERNOON = datetime(2026, 11, 8, 18, 40, tzinfo=timezone.utc)   # 13:40 EST
DAY_LATE = datetime(2026, 11, 9, 2, 10, tzinfo=timezone.utc)   # 21:10 EST


def test_every_slot_is_inside_the_window_and_unique():
    times = [(s.hour, s.minute) for s in SLOTS]
    assert times == sorted(times)
    assert times[0] == (12, 30) and times[-1] < (23, 0)
    keys = {publication_key(s, EARLY_AFTERNOON, 10, '2026-27') for s in SLOTS}
    assert len(keys) == len(SLOTS)


def test_catchup_crons_cover_the_window_without_leaving_it():
    assert '40 5 * * *' in CATCHUP_CRONS and '10 5 * * *' in CATCHUP_CRONS
    assert '40 22 * * *' in CATCHUP_CRONS and '10 23 * * *' not in CATCHUP_CRONS


def test_nothing_due_before_first_slot_and_oldest_first_after():
    early = datetime(2026, 11, 9, 10, 29, tzinfo=timezone.utc)  # 05:29 EST
    assert catchup_slots(early, {}, 10, '2026-27') == []
    due = catchup_slots(EARLY_AFTERNOON, {}, 10, '2026-27', limit=99)
    assert [(s.hour, s.minute) for s in due] == [(13, 30)]
    assert due[0].edition == 'afternoon-rotation'


def test_closed_and_exhausted_slots_are_skipped_but_held_ones_retry():
    first, second, third = sorted((s for s in SLOTS if eligible_on(s, DAY_LATE)
                                   and s.edition not in ('player-radar-comparison', 'weekly-analysis')),
                                  key=lambda s: (s.hour, s.minute))[:3]
    state = {
        publication_key(first, EARLY_AFTERNOON, 10, '2026-27'): {'status': 'delivered'},
        publication_key(second, EARLY_AFTERNOON, 10, '2026-27'): {'status': 'held', 'attempts': MAX_ATTEMPTS},
        publication_key(third, EARLY_AFTERNOON, 10, '2026-27'): {'status': 'held', 'attempts': 1},
    }
    due = catchup_slots(DAY_LATE, state, 10, '2026-27', limit=99)
    assert first not in due and second not in due and third in due


def test_a_dropped_day_is_recovered_by_a_late_run_in_oldest_first_batches():
    due = catchup_slots(DAY_LATE, {}, 10, '2026-27')
    assert len(due) == 3 and due[0].edition == 'afternoon-rotation'
    assert slot_start(SLOTS[-1], DAY_LATE).hour == 22


def _drive(monkeypatch, world, state, cron_now, **trigger):
    s, now, e, feed = world
    writes = {}
    receipts = {'test-identity:page1': {'delivered': True, 'discord_delivered': True, 'telegram_message_id': 101}}
    prices = {'as_of_utc': 'x', 'prices': {'1': 50}}
    published = []

    def read(path):
        if path == runner.STATE_FILE:
            return state
        if path == runner.RECEIPTS:
            return receipts if published else {}
        return prices if path.name == 'prices.json' else {}

    monkeypatch.setattr(runner, 'allowed', lambda when: True)
    monkeypatch.setattr(runner, 'Evidence', lambda snapshot, when: e)
    monkeypatch.setattr(runner, 'read_state', read)
    monkeypatch.setattr(runner, 'write_state', lambda path, data: writes.__setitem__(path.name, dict(data)))
    monkeypatch.setattr(runner, 'stage', lambda *a, **k: (runner.ROOT / 'outbox/t.json', 'test-identity', 1))
    def publish(when, **kwargs):
        published.append(when)
        return 0
    monkeypatch.setattr(runner, 'publish_outbox', publish)
    return runner.run(now=cron_now, snapshot=s, **(trigger or {'cron': '40 13 * * *'})), writes


def test_runner_posts_the_oldest_due_edition_and_keeps_price_baseline(monkeypatch, world):
    state = {}
    result, writes = _drive(monkeypatch, world, state, EARLY_AFTERNOON)
    assert result['confirmed_edition_deliveries'] == 1
    assert result['editions'][0]['edition'] == 'afternoon-rotation'
    assert 'prices.json' not in writes  # non-price runs no longer overwrite the baseline
    assert any(v.get('status') == 'delivered' for v in writes['autonomous_editions.json'].values())


def test_first_catchup_run_posts_the_1330_slot(monkeypatch, world):
    first_run = datetime(2026, 11, 8, 18, 40, tzinfo=timezone.utc)  # 13:40 EST
    result, _ = _drive(monkeypatch, world, {}, first_run)
    assert result['editions'][0]['edition'] == 'afternoon-rotation'


def test_manual_run_posts_only_an_already_due_edition(monkeypatch, world):
    before_first_slot = datetime(2026, 11, 9, 10, 29, tzinfo=timezone.utc)
    early_result, early_writes = _drive(monkeypatch, world, {}, before_first_slot, due=True)
    assert early_result == {'status': 'no-edition-due', 'posted': 0}
    assert early_writes == {}

    result, _ = _drive(monkeypatch, world, {}, EARLY_AFTERNOON, due=True)
    assert result['confirmed_edition_deliveries'] == 1
    assert result['editions'][0]['edition'] == 'afternoon-rotation'


def test_runs_in_quiet_hour_are_deferred_with_the_real_window():
    for when in (datetime(2026, 11, 9, 9, 59, tzinfo=timezone.utc),    # 04:59 EST
                 datetime(2026, 11, 10, 9, 0, tzinfo=timezone.utc)):   # 04:00 EST
        assert runner.run(cron='10 12 * * *', now=when)['status'] == 'deferred-outside-window'


def test_a_dropped_heartbeat_day_is_not_capped_to_two_posts(monkeypatch, world):
    """A late run must publish the whole due backlog, not just two editions.

    The per-run cap used to leave older approved slots unposted whenever GitHub
    delayed or dropped the earlier heartbeats, which is why affected days ended
    with only 3-5 posts. Each slot is already limited to once per Eastern day by
    its own receipt, so no cross-run cap may refuse a due slot.
    """
    s, now, e, feed = world
    late = datetime(2026, 11, 12, 2, 10, tzinfo=timezone.utc)   # Wednesday 21:10 EST
    due = catchup_slots(late, {}, 10, '2026-27', limit=20)
    assert len(due) > 2, 'fixture must expose more than two due slots'

    writes = {}
    receipts = {}
    staged = []

    def read(path):
        if path == runner.STATE_FILE:
            return {}
        if path == runner.RECEIPTS:
            return receipts
        return {'as_of_utc': 'x', 'prices': {'1': 50}} if path.name == 'prices.json' else {}

    def stage(slot, *a, **k):
        staged.append(slot.edition)
        return runner.ROOT / 'outbox' / f'{slot.edition}.json', f'identity-{slot.edition}', 1

    def publish(when, **kwargs):
        edition = staged.pop(0)
        # Both-platform confirmation, keyed exactly as the runner expects.
        receipts[f'identity-{edition}:page1'] = {'delivered': True,
                                                 'discord_delivered': True, 'telegram_message_id': len(receipts) + 101}
        return 0

    monkeypatch.setattr(runner, 'allowed', lambda when: True)
    monkeypatch.setattr(runner, 'Evidence', lambda snapshot, when: e)
    monkeypatch.setattr(runner, 'read_state', read)
    monkeypatch.setattr(runner, 'write_state',
                        lambda path, data: writes.__setitem__(path.name, dict(data)))
    monkeypatch.setattr(runner, 'stage', stage)
    monkeypatch.setattr(runner, 'publish_outbox', publish)
    # press_news slots are verified from the news lane, not the outbox renderer.
    import vortex.unified_runner as unified
    monkeypatch.setattr(unified, 'run', lambda **kw: {'sent': 0, 'status': 'checked'})

    # scheduled_dispatch passes catchup_limit=20 for the production heartbeat.
    result = runner.run(now=late, snapshot=s, due=True, catchup_limit=20)
    delivered = [r for r in result['editions'] if r.get('status') == 'delivered']
    # Every due slot is attempted (not just the first two) and every rendered
    # edition reaches both platforms in this single catch-up run.
    renderable = [s for s in due if s.task != 'press_news']
    assert len(result['editions']) == len(due)
    assert len(renderable) > 2
    assert len(delivered) == len(renderable)
