"""Offline official-clock, ordering, receipts and conflict regression tests."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from vortex import deadline_priority as priority, matchday_press as press
from vortex import publishing_window as window, scheduled_dispatch as dispatch
from vortex.autonomous_schedule import publication_key, season_id

D = datetime(2026, 12, 12, 13, 30, tzinfo=timezone.utc)
C = D - timedelta(minutes=105)
P = D - timedelta(minutes=150)


def fixture():
    return SimpleNamespace(gameweek=lambda: 16, teams={1: {}, 2: {}},
                           events=[{"id": 16, "deadline_time": D.isoformat()}],
                           fixtures=[{"event": 16, "team_h": 1, "team_a": 2,
                                      "kickoff_time": (D + timedelta(minutes=90)).isoformat()}])


def test_reserve_before_official_deadline_and_release_without_backfill():
    snap = fixture()
    at = D - priority.PRESS_FALLBACK_LEAD
    assert priority.focus(snap, at - priority.RESERVE - timedelta(seconds=1), {}, {}) is None
    assert priority.focus(snap, at - priority.RESERVE, {}, {}) == ("press-roundup", at, P)
    assert priority.focus(snap, at, {}, {})[0] == "press-roundup"
    assert priority.focus(snap, C, {}, {}) is None


def test_known_last_conference_is_not_moved_earlier(monkeypatch):
    now = D - timedelta(hours=8)
    day, = press.matchdays(fixture(), now)
    times = [now, now + timedelta(hours=1)]
    monkeypatch.setattr(priority, "conference_times", lambda *_: times)
    assert priority.press_target(day, {}) == times[-1] + press.REPORT_GRACE
    times.append(D - timedelta(hours=1))
    assert priority.press_target(day,{}) == D-priority.PRESS_FALLBACK_LEAD
    assert priority.focus(fixture(),C-timedelta(minutes=1),{}, {})[0]=="value-board"


def test_original_value_key_no_duplicate_both_press_receipts_required():
    snap = fixture()
    now = P - timedelta(minutes=1)
    day, = press.matchdays(snap, now)
    row = {"message": 10}
    key = publication_key(priority.VALUE_BOARD, now, 16, season_id(snap, now))
    assert key == "2026-27:GW16:task1:value-board"
    assert priority.focus(snap, now, {day["key"]: row}, {})[0] == "press-roundup"
    row["discord_message"] = "21"
    assert priority.focus(snap, now, {day["key"]: row}, {}) == ("value-board", now, C)
    assert priority.focus(snap, now, {day["key"]: row}, {key: {"status": "delivered"}}) is None


def test_priority_respects_transport_cooldown_then_reuses_existing_value_builder(monkeypatch):
    now = C - timedelta(minutes=50)
    snap = fixture()
    day, = press.matchdays(snap, now)
    monkeypatch.setattr(dispatch, "read_state", lambda path: (
        {day["key"]: {"message": 10, "discord_message": "21"}} if path == priority.PRESS_STATE else {}))
    monkeypatch.setattr(dispatch, "blocked_until", lambda _: now + timedelta(minutes=5))
    monkeypatch.setattr(dispatch, "run_editions", lambda **_: pytest.fail("still in cooldown"))
    no_press = lambda: pytest.fail("optional edit cannot preempt value")
    status = dispatch.process_gameweek_priority(snap, now, clock=lambda: now, run_press=no_press)
    assert status["next_due"]["trigger"] == (now + timedelta(minutes=5)).isoformat()
    assert status["queue_enumerated"] is False
    monkeypatch.setattr(dispatch, "blocked_until", lambda _: None)
    def value(**kw):
        assert kw["snapshot"] is snap and kw["selected_slots"] == [priority.VALUE_BOARD]
        assert window.active_cutoff() == C
        with pytest.raises(window.QuietHour, match="no late publication"):
            window.assert_allowed(C)
        return {"editions": [{"status": "delivered"}]}
    monkeypatch.setattr(dispatch, "run_editions", value)
    sent = dispatch.process_gameweek_priority(snap, now, clock=lambda: now, run_press=no_press)
    assert sent["new_posts"] == 1
    assert window.active_cutoff() is None


def test_no_value_transport_without_deadline_context(monkeypatch, tmp_path):
    from vortex import outbox
    monkeypatch.setenv("FPL_PROTECT_GAMEWEEK_DEADLINE", "true")
    monkeypatch.setattr(outbox, 'QUEUE', tmp_path)
    file = tmp_path / 'manual.json'
    file.write_text('{"edition":"value-board","publish_at":"2026-12-12T10:00:00Z"}')
    assert list(outbox.queued_files(C)) == []
    assert outbox.run(now=C, target_file=file) == 0


@pytest.mark.parametrize("shift", [0, 2, 4, 6, 10])
def test_press_value_follow_official_deadline_on_any_weekday(shift):
    from copy import deepcopy
    snap = deepcopy(fixture())
    deadline = D + timedelta(days=shift)
    current = deadline - priority.PRESS_FALLBACK_LEAD
    snap.events[0]["deadline_time"] = deadline.isoformat()
    snap.fixtures[0]["kickoff_time"] = (deadline + timedelta(minutes=90)).isoformat()
    day, = press.matchdays(snap,current)
    focus = priority.focus(snap,current,{},{})
    assert focus[0] == "press-roundup" and focus[2] == deadline - timedelta(minutes=150)
    assert priority.focus(snap,current,{day["key"]:{"message":10,"discord_message":"21"}},{})[0] == "value-board"


def test_value_completion_returns_same_regular_queue_after_cooldown(monkeypatch):
    now = C-timedelta(minutes=90)
    day, = press.matchdays(fixture(),now)
    monkeypatch.setattr(dispatch,"read_state",lambda path: (
        {day["key"]:{"message":10,"discord_message":"21"}} if path == priority.PRESS_STATE else {}))
    deadlines=iter([None, now+timedelta(minutes=45)])
    monkeypatch.setattr(dispatch,"blocked_until",lambda _:next(deadlines))
    monkeypatch.setattr(dispatch,"run_editions",lambda **_:{"editions":[{"status":"delivered"}]})
    result=dispatch.process_gameweek_priority(fixture(),now,clock=lambda:now,
              run_press=lambda:pytest.fail("Value Board already had both press receipts"))
    assert result["next_due"]=={"post":"due-queue","trigger":(now+timedelta(minutes=45)).isoformat()}
    assert not result["queue_enumerated"] and result["new_posts"]==1
    assert dispatch.followup_wait(result,now,now)==2701


def test_only_actual_reserved_intervals_are_saved_and_do_not_merge_gap():
    now=C-timedelta(minutes=90)
    state={}
    def write(_path,value): state.update(value)
    def read(_path): return state
    end=now+timedelta(minutes=45)
    priority.reserve_regular_window(now,priority.report(now,("press-roundup",end,C)),read,write,None)
    date=now.astimezone(priority.ZONE).date().isoformat()
    assert state[date]==[{"start":now.isoformat(),"end":end.isoformat()}]
    later=end+timedelta(minutes=20)
    priority.reserve_regular_window(later,priority.report(later,("value-board",later,C)),read,write,None)
    assert len(state[date])==2 and state[date][1]["start"]==later.isoformat()
    priority.reserve_regular_window(now+timedelta(minutes=1),{},read,write,None)
    assert len(state[date])==2


def test_missing_or_late_press_releases_value_without_waiting(monkeypatch):
    now=P
    snap=fixture()
    monkeypatch.setattr(dispatch,"read_state",lambda _: {})
    monkeypatch.setattr(dispatch,"blocked_until",lambda _:None)
    def value(**kw):
        assert kw["selected_slots"]==[priority.VALUE_BOARD]
        assert window.active_cutoff()==C
        return {"editions":[{"status":"delivered"}]}
    monkeypatch.setattr(dispatch,"run_editions",value)
    result=dispatch.process_gameweek_priority(snap,now,clock=lambda:now,
               run_press=lambda:pytest.fail("late press should never hold Value"))
    assert result["new_posts"]==1
