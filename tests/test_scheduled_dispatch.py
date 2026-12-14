"""Regression tests for the compact, fully automated GitHub publishing heartbeat."""
from datetime import datetime, timezone
from pathlib import Path
import json
import pytest
from vortex import scheduled_dispatch as dispatcher
from vortex.autonomous_schedule import CLOCK_CRON

OPEN = datetime(2026, 11, 10, 18, 0, tzinfo=timezone.utc)   # 13:00 EST
CLOSED = datetime(2026, 11, 10, 9, 5, tzinfo=timezone.utc)  # 04:05 EST

def test_heartbeat_covers_all_utc_hours_with_eastern_runtime_guard():
    workflow = (Path(__file__).resolve().parents[1] /
                '.github/workflows/telegram-daily.yml').read_text()
    assert workflow.count('- cron:') == 13
    for prep in ('5,20,35,50 22,23 * * 3,4', '5,20,35 0 * * 4,5'):
        assert f"github.event.schedule == '{prep}'" in workflow
        assert f"github.event.schedule != '{prep}'" in workflow
    assert f"cron: '{CLOCK_CRON}'" in workflow
    assert 'timezone:' not in workflow
    assert "cron: '43 * * * *'" in workflow
    assert "cron: '13 * * * *'" in workflow
    assert 'python -m vortex.scheduled_dispatch' in workflow
    assert "python -m vortex.autonomous_runner --manual" not in workflow


def _eastern_ticks(local_day):
    """Expand the actual UTC workflow clocks across the Eastern day."""
    import re
    from datetime import timedelta

    workflow = (Path(__file__).resolve().parents[1] /
                '.github/workflows/telegram-daily.yml').read_text()
    minutes = [int(value) for value in re.findall(r"- cron: '(\d+) \* \* \* \*'", workflow)]
    first = datetime.combine(local_day, datetime.min.time(), dispatcher.ET).astimezone(timezone.utc)
    ticks = ((first + timedelta(hours=hour, minutes=minute)).astimezone(dispatcher.ET)
             for hour in range(25) for minute in minutes)
    return sorted((tick for tick in ticks if tick.date() == local_day), key=lambda t: t.astimezone(timezone.utc))


def test_heartbeat_covers_every_eastern_editorial_day_including_dst_days():
    """Every real quarter-hour tick is accepted except in the quiet hour."""
    from datetime import date, timedelta
    for local_day, count in ((date(2026, 3, 8), 88), (date(2026, 11, 1), 96),
                             (date(2026, 7, 15), 92), (date(2026, 11, 11), 92)):
        ticks = _eastern_ticks(local_day)
        accepted = [t for t in ticks if dispatcher.allowed(t)]
        rejected = [(t.hour, t.minute) for t in ticks if not dispatcher.allowed(t)]
        assert rejected == [(4, 13), (4, 27), (4, 43), (4, 58)]
        assert len(accepted) == count
        assert (accepted[0].hour, accepted[0].minute) == (0, 13)
        assert (accepted[-1].hour, accepted[-1].minute) == (23, 58)
        utc = [t.astimezone(timezone.utc) for t in accepted]
        assert all( timedelta(minutes=14) <= right - left <= timedelta(minutes=75)
                    for left, right in zip(utc, utc[1:]))


def test_posting_window_overnight_across_dst():
    from vortex.publishing_window import publishing_date, window_end
    for month, day in ((11, 12), (7, 15), (3, 8), (11, 1)):
        close = datetime(2026, month, day, 4, tzinfo=dispatcher.ET)
        assert dispatcher.allowed(close.replace(hour=3, minute=59))
        assert not dispatcher.allowed(close)
        assert not dispatcher.allowed(close.replace(minute=59))
        assert dispatcher.allowed(close.replace(hour=5))
        assert dispatcher.allowed(close.replace(hour=23, minute=59))
        assert window_end(close.replace(hour=3)) == close
        assert publishing_date(close.replace(hour=3)) != close.date()
        assert publishing_date(close.replace(hour=5)) == close.date()

def test_off_hours_does_not_attempt_any_delivery(monkeypatch):
    monkeypatch.setattr(dispatcher, 'collect_snapshot',
                        lambda: (_ for _ in ()).throw(AssertionError('offline')))
    assert dispatcher.run(now=CLOSED)['status'] == 'deferred-outside-window'

def test_due_legacy_deduplicates_existing_two_platform_receipts():
    sunday = datetime(2026, 11, 16, 19, tzinfo=dispatcher.ET)
    ledger = {'2026-11-16:elite:GW11':
              {'delivered': True, 'discord_delivered': True}}
    due = dispatcher.due_legacy(sunday, ledger, {})
    assert due is not None and due[1] != 'elite'


def test_monday_fdr_is_only_listed_after_15_and_never_uses_a_new_receipt_for_retry():
    sunday = datetime(2026, 11, 16, 15, tzinfo=dispatcher.ET)
    key = '2026-11-16:elite'
    mini = {'2026-11-16:mini-league-buy-hold': {'delivered': True, 'discord_delivered': True}}
    assert list(dispatcher.legacy_jobs(sunday.replace(hour=14, minute=59), mini, {})) == []
    assert list(dispatcher.legacy_jobs(sunday, mini, {})) == [(sunday,key,'elite','0 15 * * 1')]
    assert not list(dispatcher.legacy_jobs(sunday.replace(day=15), {}, {}))
    held = {key: {'status':'held','attempts':1}}
    known_partial = {key: {'delivered':True}}
    assert list(dispatcher.legacy_jobs(sunday, mini | known_partial, held)) == [(sunday,key,'elite','0 15 * * 1')]
    for flag in ('discord_send_pending','discord_delivered'):
        assert not list(dispatcher.legacy_jobs(sunday, mini | {key: {'delivered':True,flag:True}}, held))


def test_monday_fdr_waits_for_real_cooldown(monkeypatch, tmp_path):
    from datetime import timedelta
    from types import SimpleNamespace
    from vortex import telegram_spacing

    sunday = datetime(2026, 11, 16, 15, tzinfo=dispatcher.ET)
    monkeypatch.setenv('FPL_TELEGRAM_SPACING','true')
    monkeypatch.setattr(telegram_spacing,'COOLDOWN',tmp_path / 'spacing.json')
    for name in ('REPORT','AUDIT','LEGACY','LEGACY_RECEIPTS','STATE_FILE','NEWS_PENDING',
                 'NEWS_RECEIPTS','OUTBOX_STATUS','RECEIPTS'):
        monkeypatch.setattr(dispatcher,name,tmp_path / name)
    monkeypatch.setattr(dispatcher,'catchup_slots',lambda *_a, **_k: [])
    monkeypatch.setattr(dispatcher,'special_triggers',lambda *_a: [])
    monkeypatch.setattr(dispatcher,'queued_files',lambda *_a: [])
    monkeypatch.setattr(dispatcher,'run_legacy',lambda *_a, **_k: pytest.fail('still cooling down'))
    mini_receipts = {'2026-11-16:mini-league-buy-hold': {'delivered': True, 'discord_delivered': True}}
    dispatcher.write_state(dispatcher.LEGACY_RECEIPTS, mini_receipts)
    telegram_spacing.checkpoint(sunday - timedelta(minutes=30))
    snapshot = SimpleNamespace(gameweek=lambda: 15,events=[],fixtures=[])
    report = dispatcher.run(now=sunday,snapshot=snapshot)
    next_send = sunday + timedelta(minutes=15)
    assert report['new_posts'] == 0
    assert report['next_due']['post'] == 'elite'
    assert report['next_telegram_at'] == next_send.isoformat()
    assert dispatcher.followup_wait(report,sunday,sunday) == 901
    assert telegram_spacing.blocked_until(next_send) is None
    assert next(dispatcher.legacy_jobs(next_send,mini_receipts,{}))[2] == 'elite'

def test_dispatch_orders_all_due_lanes_and_continues_after_failure(monkeypatch, tmp_path):
    from datetime import timedelta
    from types import SimpleNamespace
    from vortex.autonomous_schedule import Slot

    state = {}
    calls = []
    legacy_slot = OPEN - timedelta(hours=2)
    outbox_slot = OPEN - timedelta(hours=1)
    paths = {'REPORT': 'report', 'AUDIT': 'audit', 'LEGACY': 'checks',
             'LEGACY_RECEIPTS': 'legacy', 'STATE_FILE': 'editorial',
             'NEWS_PENDING': 'news-pending', 'NEWS_RECEIPTS': 'news',
             'OUTBOX_STATUS': 'outbox-status', 'RECEIPTS': 'receipts'}
    for name, filename in paths.items():
        monkeypatch.setattr(dispatcher, name, tmp_path / filename)
    monkeypatch.setattr(dispatcher, 'read_state', lambda path: state.get(path.name, {}).copy())
    monkeypatch.setattr(dispatcher, 'write_state', lambda path, data: state.update({path.name: data.copy()}))
    monkeypatch.setattr(dispatcher, 'collect_snapshot',
                        lambda: SimpleNamespace(gameweek=lambda: 11, events=[]))
    monkeypatch.setattr(dispatcher, 'Evidence', lambda *args: object())
    monkeypatch.setattr(dispatcher, 'catchup_slots', lambda *a, **k: [Slot('task1', 'edition', 12, 30)])
    monkeypatch.setattr(dispatcher, 'special_triggers',
                        lambda *a: [(Slot('task1', 'special', 0), OPEN + timedelta(hours=1))])
    monkeypatch.setattr(dispatcher, 'legacy_jobs',
                        lambda *a: [(legacy_slot, 'legacy-id', 'legacy', 'test')])
    monkeypatch.setattr(dispatcher, 'queued_files',
                        lambda *a: [(outbox_slot, tmp_path / 'later.json')])

    def legacy(*args, **kwargs):
        calls.append('legacy')
        kwargs['audit']['error'] = 'Required data missing'
        return 1

    def outbox(*args, **kwargs):
        calls.append('outbox')
        state['receipts'] = {'new': {'delivered': True, 'telegram_message_id': 123}}
        return 0

    def edition(**kwargs):
        calls.append('editorial')
        assert kwargs['selected_slots'][0].edition == 'edition'
        return {'editions': [{'status': 'generated', 'generated': True}]}

    monkeypatch.setattr(dispatcher, 'run_legacy', legacy)
    monkeypatch.setattr(dispatcher, 'run_outbox', outbox)
    monkeypatch.setattr(dispatcher, 'run_editions', edition)
    report = dispatcher.run(now=OPEN, cron='13 * * * *')
    assert calls == ['legacy', 'outbox', 'editorial']
    assert report['new_posts'] == report['posts_generated'] == report['posts_retry_pending'] == 1
    assert report['posts_due'] == 3
    assert report['pending_triggers'][0]['post'] == 'special'
    assert state['audit']['later.json']['telegram_message_ids'] == [123]
    assert state['audit']['legacy-id']['error'] == 'Required data missing'


def test_cooldown_persists_between_publishers_and_skips_data_fetch(monkeypatch, tmp_path):
    from datetime import timedelta
    from vortex import telegram_spacing, telegram

    monkeypatch.setenv("FPL_TELEGRAM_SPACING", "true")
    monkeypatch.setattr(telegram_spacing, "STATE", tmp_path)
    monkeypatch.setattr(telegram_spacing, "COOLDOWN", tmp_path / "spacing.json")
    monkeypatch.setattr(dispatcher, "REPORT", tmp_path / "report.json")
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(dispatcher, "allowed", lambda now: True)
    monkeypatch.setattr(dispatcher, "collect_snapshot", lambda: pytest.fail("Cooldown must skip network reads"))
    send_calls = []

    def send(method, data, files):
        send_calls.append(method)
        return {"ok": True, "result": {"message_id": 101}}

    first = telegram.TelegramClient("test", "test")
    monkeypatch.setattr(first, "_request", send)
    assert first.send_text("One") == 101
    second = telegram.TelegramClient("test", "test")
    monkeypatch.setattr(second, "_request", send)
    with pytest.raises(telegram_spacing.DeliveryDeferred):
        second.send_text("Two")
    assert send_calls == ["sendMessage"]
    report = dispatcher.run(now=now + timedelta(minutes=15))
    assert report["status"] == "deferred-telegram-spacing"
    assert report["posts_failed"] == report["posts_retry_pending"] == 0
    assert report["queue_enumerated"] is False and report["posts_due"] is None
    assert report["next_due"]["trigger"] == report["next_telegram_at"]
    assert datetime.fromisoformat(report["next_telegram_at"]) >= now + timedelta(minutes=45)
    assert telegram_spacing.blocked_until(datetime.fromisoformat(report["next_telegram_at"])) is None


def test_exact_check_is_configured_for_all_fixed_slots_across_dst():
    import re
    from datetime import date
    from vortex.autonomous_schedule import SLOTS
    from vortex.schedule import legacy_slots

    workflow = (Path(__file__).resolve().parents[1] /
                '.github/workflows/telegram-daily.yml').read_text()
    evening_checks = {(int(hour), int(minute))
                      for minute, hours in re.findall(r"- cron: '(15|45) ([0-9,]+) \* \* \*'", workflow)
                      for hour in hours.split(',')}
    exact_checks = {(hour, minute) for hour in (0, 1, 2, 3, *range(9, 24))
                    for minute in (0, 30)} | evening_checks
    for day in (date(2026, 11, 17), date(2027, 7, 20), date(2026, 11, 22), date(2027, 7, 18)):
        local = datetime(day.year, day.month, day.day, tzinfo=dispatcher.ET)
        configured = set(legacy_slots(local).values()) | {(s.hour, s.minute) for s in SLOTS}
        for hour, minute in configured:
            trigger = datetime(day.year, day.month, day.day, hour, minute,
                               tzinfo=dispatcher.ET).astimezone(timezone.utc)
            weekday_check = ("45 22,23 * * 1,2" in workflow and trigger.weekday() in (0,1)
                             and (trigger.hour, trigger.minute) in {(22,45),(23,45)})
            assert (trigger.hour, trigger.minute) in exact_checks or weekday_check


def test_followup_wait_obeys_cooldown_and_publishing_window():
    now = datetime(2026, 11, 17, 2, 30, tzinfo=timezone.utc)
    latest = {'at': now.isoformat(),
              'next_due': {'trigger': datetime(2026, 11, 17, 2, 40, tzinfo=timezone.utc).isoformat()}}
    cooldown = datetime(2026, 11, 17, 3, 15, tzinfo=timezone.utc)
    assert dispatcher.followup_wait(latest, now, now, cooldown) == 2701
    assert dispatcher.followup_wait(latest, now, cooldown) == 0
    closed = datetime(2026, 11, 17, 9, 0, tzinfo=timezone.utc)
    assert dispatcher.followup_wait(latest, now, now, closed) == 0
    assert dispatcher.followup_wait({}, datetime(2026, 11, 17, 9, 30, tzinfo=timezone.utc), now) == 1801


def test_fixed_times_leave_telegram_spacing_on_each_weekday():
    from vortex.autonomous_schedule import SLOTS, eligible_on, slot_start
    from vortex.schedule import legacy_slots
    from vortex.daily_cutover import slots as daily_slots
    from vortex.telegram_spacing import GAP

    for day in range(16, 23):
        now = datetime(2026, 11, day, 12, tzinfo=dispatcher.ET)
        editorial = [(slot_start(slot, now), slot.edition) for slot in (*SLOTS, *daily_slots(now))
                     if eligible_on(slot, now)]
        legacy = [(now.replace(hour=hour, minute=minute), name)
                  for name,(hour,minute) in legacy_slots(now).items()]
        slots = sorted(editorial + legacy)
        overlaps = [(left,right) for (a,left),(b,right) in zip(slots, slots[1:]) if b-a<GAP]
        # Existing editorial slots retain their own times. The common
        # runtime cooldown arbitrates newer boards near any existing slot.
        from vortex.schedule import WEEKLY_TIMES
        assert all(a in WEEKLY_TIMES or b in WEEKLY_TIMES for a,b in overlaps)


def test_weekly_stats_uses_existing_receipt_and_bounded_known_partial_retries():
    sunday = datetime(2026, 11, 23, 19, 30, tzinfo=dispatcher.ET)
    key = '2026-11-23:daily_stats'
    def stats_jobs(now, ledger, checks):
        return [job for job in dispatcher.legacy_jobs(now, ledger, checks) if job[2]=='daily_stats']
    assert not stats_jobs(sunday.replace(hour=19,minute=29), {}, {})
    assert stats_jobs(sunday, {}, {}) == [(sunday,key,'daily_stats','30 19 * * 1')]
    assert not stats_jobs(sunday.replace(day=24), {}, {})
    held = {key: {'status':'held','attempts':1}}
    assert stats_jobs(sunday,{key:{'delivered':True}},held)
    for flag in ('discord_send_pending','discord_delivered'):
        assert not stats_jobs(sunday,{key:{'delivered':True,flag:True}},held)

def test_retired_evening_has_no_legacy_publication_slot():
    from vortex.schedule import SLOT_CRONS, SLOT_HOURS, resolve_slot

    assert 'evening' not in SLOT_CRONS.values()
    assert 'evening' not in SLOT_HOURS
    with pytest.raises(ValueError):
        resolve_slot('evening', None, OPEN)


def test_price_research_during_cooldown_keeps_a_usable_baseline(monkeypatch, tmp_path):
    from datetime import timedelta
    from types import SimpleNamespace
    from vortex.price_prediction_board import ownership_trend

    monkeypatch.setattr(dispatcher, 'STATE_FILE', tmp_path / 'editorial.json')
    monkeypatch.setattr(dispatcher, 'REPORT', tmp_path / 'report.json')
    monkeypatch.setattr(dispatcher, 'blocked_until', lambda now: now + timedelta(minutes=45))
    monkeypatch.setattr(dispatcher, 'collect_snapshot', lambda: pytest.fail('Unexpected network read'))
    monkeypatch.setattr(dispatcher, 'run_editions', lambda **kw: pytest.fail('Unexpected publication'))
    dispatcher.write_state(dispatcher.STATE_FILE, {'existing-edition': {'status': 'delivered'}})

    def snapshot(minutes, ownership):
        return SimpleNamespace(fetched_at=OPEN + timedelta(minutes=minutes), game_config={},
                               players=[{'code': 101, 'selected_by_percent': ownership}])

    for minute, value in ((0, '10.0'), (15, '10.3'), (16, '10.4'), (21, None)):
        current = snapshot(minute, value)
        report = dispatcher.run(now=current.fetched_at, snapshot=current)
        assert report['new_posts'] == 0
    state = dispatcher.read_state(dispatcher.STATE_FILE)
    assert state['_price_ownership']['at'] == snapshot(15, '').fetched_at.isoformat()
    assert state['existing-edition']['status'] == 'delivered'
    current = snapshot(16, '10.4')
    baseline = dispatcher.record_price_ownership(current, state)
    assert ownership_trend(current, baseline, current.players[0]) == 0.4


def test_press_priority_survives_ownership_journal_failure(monkeypatch):
    from types import SimpleNamespace
    from vortex import matchday_press, monday_intelligence

    monkeypatch.setenv('GITHUB_EVENT_NAME', 'schedule')
    monkeypatch.setattr(dispatcher, 'collect_snapshot', lambda: SimpleNamespace(game_config={}))
    monkeypatch.setattr(monday_intelligence, 'research_due', lambda now: False)
    monkeypatch.setattr(matchday_press, 'run', lambda *args, **kwargs: True)

    def unavailable(path):
        raise OSError('journal unavailable')

    monkeypatch.setattr(dispatcher, 'read_state', unavailable)
    monkeypatch.setattr(dispatcher, 'run', lambda **kwargs: pytest.fail('Press already claimed this pass'))
    assert dispatcher.main() == 1

def test_followup_continues_past_midnight_but_not_past_four():
    now = datetime(2026, 11, 17, 23, 45, tzinfo=dispatcher.ET)
    target = datetime(2026, 11, 18, 0, 15, tzinfo=dispatcher.ET)
    report = {"at": now.isoformat(), "next_due": {"trigger": target.isoformat()}}
    assert dispatcher.followup_wait(report, now, now) == 1801
    closing = target.replace(hour=3, minute=50)
    report = {"at": closing.isoformat(), "next_due": {"trigger": closing.replace(hour=4, minute=0).isoformat()}}
    assert dispatcher.followup_wait(report, closing, closing) == 0

def test_transport_rechecks_window_after_rate_limit_sleep(monkeypatch):
    from types import SimpleNamespace
    from vortex import telegram, publishing_window
    calls = []
    checks = iter([True, False])
    monkeypatch.setenv("FPL_PUBLISH_WINDOW_ENFORCED", "true")
    monkeypatch.setattr(publishing_window, "allowed", lambda *_: next(checks))
    monkeypatch.setattr(telegram.time, "sleep", lambda *_: None)
    def rate_limit(*args, **kwargs):
        calls.append("attempt")
        return SimpleNamespace(status_code=429, json=lambda:{"parameters":{"retry_after":1}})
    monkeypatch.setattr(telegram.requests, "post", rate_limit)
    with pytest.raises(publishing_window.QuietHour) as reject:
        telegram.TelegramClient(token="offline-stub", chat_id="offline-stub")._request("sendPhoto", {})
    assert reject.value.confirmed_rejection
    assert calls == ["attempt"]


def test_manual_due_queue_uses_daily_price_recovery(monkeypatch):
    from types import SimpleNamespace
    from vortex import daily_price_observer, daily_price_schedule, fixture_dispatch
    from vortex import deadline_market

    source = SimpleNamespace()
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.delenv("FPL_FIXTURE_PLAN_SHADOW", raising=False)
    monkeypatch.setattr(dispatcher, "collect_snapshot", lambda: source)
    monkeypatch.setattr(dispatcher, "retry_source", lambda fn: fn())
    monkeypatch.setattr(dispatcher, "refreshed_only", lambda: True)
    monkeypatch.setattr(dispatcher, "new_daily_prices", lambda: True)
    monkeypatch.setattr(fixture_dispatch, "live_enabled", lambda _: True)
    monkeypatch.setattr(deadline_market, "fixture_hours", lambda _: False)
    monkeypatch.setattr(daily_price_observer, "observe", lambda *args: None)
    result = {"status": "price-reserved", "new_posts": 1}
    calls = []
    def tick(snapshot, now, **kwargs):
        calls.append(snapshot)
        return result
    monkeypatch.setattr(daily_price_schedule, "tick", tick)
    monkeypatch.setattr(dispatcher, "write_state", lambda *args: None)
    assert dispatcher.main() == 0
    assert calls == [source]


def test_fixture_followup_uses_numbered_pending_plan_and_cooldown():
    from datetime import timedelta
    now = datetime(2026, 12, 8, 11, 37, tzinfo=dispatcher.ET)
    report = {
        "at": now.isoformat(), "status": "fixture-published", "queue_enumerated": True,
        "pending": [
            {"number": 5, "status": "planned", "at": (now + timedelta(minutes=23)).isoformat()},
            {"number": 6, "status": "planned", "at": (now + timedelta(hours=4)).isoformat()},
        ],
    }
    cooldown = now + timedelta(minutes=45)
    assert dispatcher.followup_wait(report, now, now, cooldown) == 2701
    assert dispatcher.followup_wait(report, now, now) == 1381
    assert dispatcher.followup_wait(report, now, now + timedelta(seconds=1), cooldown) == 0
    assert dispatcher.followup_wait({**report, "queue_enumerated": False}, now, now, cooldown) == 0


def test_fixture_followup_ignores_unusable_and_out_of_day_rows():
    from datetime import timedelta
    now = datetime(2026, 12, 8, 19, 0, tzinfo=dispatcher.ET)
    report = {
        "at": now.isoformat(), "status": "fixture-published", "queue_enumerated": True,
        "pending": [
            {"status": "planned", "at": "bad"},
            {"status": "planned", "at": "2026-12-08T19:30:00"},
            {"status": "planned", "at": None},
            {"status": "sent", "at": (now + timedelta(minutes=10)).isoformat()},
            {"status": "planned", "reason": "Delivery needs reconciliation",
             "at": (now + timedelta(minutes=15)).isoformat()},
            {"status": "planned", "at": (now + timedelta(days=1)).isoformat()},
        ],
    }
    assert dispatcher.followup_wait(report, now, now) == 0
    report["pending"].append({"status": "planned", "at": (now + timedelta(hours=2)).isoformat()})
    assert dispatcher.followup_wait(report, now, now) == 0


def test_production_heartbeat_bridges_actual_december_ninth_gap():
    from datetime import timedelta
    now = datetime(2026, 12, 9, 6, 41, 39, tzinfo=dispatcher.ET)
    due = now.replace(hour=8, minute=0, second=0)
    cooldown = now.replace(hour=7, minute=26, second=37)
    report = {"at": now.isoformat(), "status": "fixture-published",
              "fixture_pending_count": 21, "queue_enumerated": True,
              "next_due": {"trigger": due.isoformat()}}
    assert dispatcher.followup_wait(report, now, now, cooldown) == 0
    assert dispatcher.production_followup_wait(report, now, now, cooldown) == 900
    report["next_protected_check"] = now.replace(hour=6, minute=50, second=0).isoformat()
    assert dispatcher.production_followup_wait(report, now, now, cooldown) == 502


@pytest.mark.parametrize("day", range(7))
@pytest.mark.parametrize("month", (7, 12))
def test_production_heartbeat_works_every_weekday_in_est_and_edt(day, month):
    from datetime import timedelta
    now = datetime(2026, month, 7+day, 12, 0, tzinfo=dispatcher.ET)
    report = {"at": now.isoformat(), "status": "fixture-published",
              "fixture_pending_count": 2,
              "next_due": {"trigger": (now+timedelta(minutes=79)).isoformat()}}
    for minutes in (0, 15, 30, 45, 60, 75):
        current = now+timedelta(minutes=minutes)
        report["at"] = current.isoformat()
        wait = dispatcher.production_followup_wait(report, current, current)
        assert 0 < wait <= 900
    assert dispatcher.production_followup_wait(report, current, current) == 241


def test_production_heartbeat_preserves_protected_price_wake_despite_cooldown():
    from datetime import timedelta
    now = datetime(2026, 12, 9, 6, 56, tzinfo=dispatcher.ET)
    due = now.replace(hour=7, minute=0)
    report = {"at": now.isoformat(), "status": "price-reserved",
              "next_due": {"trigger": due.isoformat()}}
    assert dispatcher.production_followup_wait(report, now, now, due+timedelta(minutes=26)) == 241


def test_production_heartbeat_stale_report_horizon_and_quiet_hour():
    from datetime import timedelta
    now = datetime(2026, 12, 9, 8, 0, tzinfo=dispatcher.ET)
    report = {"at": now.isoformat(), "status": "fixture-published",
              "fixture_pending_count": 2,
              "next_due": {"trigger": (now+timedelta(minutes=79)).isoformat()}}
    assert dispatcher.production_followup_wait(report, now, now+timedelta(seconds=1)) == 0
    far = {**report, "next_due": {"trigger": (now+timedelta(minutes=101)).isoformat()}}
    assert dispatcher.production_followup_wait(far, now, now) == 0
    overdue = {**report, "next_due": {"trigger": (now-timedelta(minutes=1)).isoformat()}}
    assert dispatcher.production_followup_wait(overdue, now, now) == 301
    assert dispatcher.production_followup_wait({**overdue, "fixture_pending_count": 0}, now, now) == 0
    closing = now.replace(hour=3, minute=50)
    closed = {"at": closing.isoformat(), "fixture_pending_count": 1,
              "next_due": {"trigger": closing.replace(hour=4, minute=0).isoformat()}}
    assert dispatcher.production_followup_wait(closed, closing, closing) == 0
    quiet = now.replace(hour=4, minute=30)
    assert dispatcher.production_followup_wait({}, quiet, quiet) == 1801


@pytest.mark.parametrize("numbered_only", (False, True))
@pytest.mark.parametrize("legacy_today", (False, True))
def test_followup_does_not_schedule_disabled_editorial_slots(monkeypatch, tmp_path,
                                                            numbered_only, legacy_today):
    from datetime import timedelta
    from types import SimpleNamespace
    from vortex.autonomous_schedule import Slot
    from vortex import daily_cutover, unified_runner

    now = datetime(2026, 12, 13, 13, 45, tzinfo=dispatcher.ET)
    for name in ('REPORT', 'AUDIT', 'LEGACY', 'LEGACY_RECEIPTS', 'STATE_FILE',
                 'NEWS_PENDING', 'NEWS_RECEIPTS', 'OUTBOX_STATUS', 'RECEIPTS'):
        monkeypatch.setattr(dispatcher, name, tmp_path / name)
    monkeypatch.setattr(dispatcher, 'refreshed_only', lambda: numbered_only)
    monkeypatch.setattr(dispatcher, 'spacing_enabled', lambda: False)
    monkeypatch.setattr(dispatcher, 'blocked_until', lambda *_: None)
    monkeypatch.setattr(dispatcher, 'SLOTS', (Slot('task2', 'scouting-rotation', 14, 30),))
    monkeypatch.setattr(daily_cutover, 'slots', lambda *_: [])
    monkeypatch.setattr(dispatcher, 'catchup_slots', lambda *a, **k: [])
    monkeypatch.setattr(dispatcher, 'special_triggers', lambda *_: [])
    monkeypatch.setattr(dispatcher, 'legacy_jobs', lambda *_: [])
    monkeypatch.setattr(dispatcher, 'legacy_slots', lambda at: {
        'review': (17, 30),
        **({'elite': (19, 0)} if legacy_today or at.date() > now.date() else {}),
    })
    monkeypatch.setenv('FPL_FIXTURE_LIVE', 'false')
    monkeypatch.setattr(dispatcher, 'queued_files', lambda *_: [])
    monkeypatch.setattr(unified_runner, 'rotation_due', lambda *_: False)
    monkeypatch.setattr(unified_runner, 'rotation_research_due', lambda *_: False)
    monkeypatch.setattr(unified_runner, 'rotation_target', lambda *_: None)
    monkeypatch.setattr(unified_runner, 'prepare_rotation_research', lambda *a, **k: None)
    snapshot = SimpleNamespace(gameweek=lambda: 16, events=[], fixtures=[])
    report = dispatcher.run(now=now, cron='43 * * * *', snapshot=snapshot)
    if numbered_only:
        target_day = now if legacy_today else now + timedelta(days=1)
        assert report['next_due'] == {'post': 'elite',
                                     'trigger': target_day.replace(hour=19, minute=0).isoformat()}
    else:
        assert report['next_due']['post'] == 'scouting-rotation'
        assert report['next_due']['trigger'] == now.replace(hour=14, minute=30).isoformat()
    assert report['telegram_messages_sent'] == 0


def test_legacy_wake_gate_respects_native_cutover_and_anchored_editions(monkeypatch):
    monkeypatch.setenv('FPL_REFRESHED_ONLY', 'true')
    monkeypatch.setenv('FPL_FIXTURE_LIVE', 'true')
    monkeypatch.setenv('FPL_FIXTURE_LIVE_START', '2026-12-13T15:00:00-05:00')
    before = datetime(2026, 12, 13, 14, 45, tzinfo=dispatcher.ET)
    after = before.replace(hour=15)
    assert dispatcher.legacy_route_active('elite', before)
    assert not dispatcher.legacy_route_active('elite', after)
    assert not dispatcher.legacy_route_active('review', before)
    assert not dispatcher.legacy_route_active('price-prediction', after)


def test_publisher_refreshes_dependencies_after_receipt_rebase_and_followup_pull(tmp_path):
    """Replay the workflow's actual function without network or delivery."""
    import subprocess
    import textwrap

    workflow = (Path(__file__).resolve().parents[1] /
                '.github/workflows/telegram-daily.yml').read_text()
    start = workflow.index('            installed_requirements=$(git hash-object requirements.txt)')
    end = workflow.index('            for pass', start)
    fragment = textwrap.dedent(workflow[start:end])
    assert 'bash .github/scripts/persist-publishing-receipts.sh\n              # Persisting receipts may itself rebase onto newer main.\n              refresh_renderer_dependencies' in workflow
    assert 'git pull --ff-only origin main\n              refresh_renderer_dependencies' in workflow
    (tmp_path / 'requirements.txt').write_text('old\n')
    shell = r'''
set -euo pipefail
git() {
    if [[ "$1" == hash-object ]]; then
        sha256sum "$2" | cut -d ' ' -f 1
    else
        return 99
    fi
}
python() {
    printf '%s\n' "$*" >> installs.log
}
''' + fragment + r'''
refresh_renderer_dependencies
printf 'rebased\n' > requirements.txt
refresh_renderer_dependencies
refresh_renderer_dependencies
printf 'pulled\n' > requirements.txt
refresh_renderer_dependencies
refresh_renderer_dependencies
'''
    subprocess.run(['bash', '-c', shell], cwd=tmp_path, check=True)
    assert (tmp_path / 'installs.log').read_text().splitlines() == [
        '-m pip install -r requirements.txt', '-m pip install -r requirements.txt'
    ]
