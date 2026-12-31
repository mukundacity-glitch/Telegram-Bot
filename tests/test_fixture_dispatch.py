"""Route without real Telegram/Discord calls."""
import json
import pytest
from datetime import date, timedelta
from types import SimpleNamespace

from test_fixture_schedule import START, fixtures
from vortex import fixture_competitions, fixture_dispatch
from vortex.fixture_briefing import enrich
from vortex.fixture_schedule import eastern_at, plan_cycle
from vortex.schedule import resolve_slot


def snapshot(at):
    events,matches=fixtures()
    return SimpleNamespace(events=events,fixtures=matches,fetched_at=at,gameweek=lambda:15,teams={})


def test_due_render_routes_even_after_a_delayed_github_run(tmp_path,monkeypatch):
    at=eastern_at(START,8,13)
    def publish(key,source,now,audit):
        assert key=="form-minutes-targets"
        assert resolve_slot("auto","0 7 * * 2",now)==key
        (tmp_path/"deliveries.json").write_text(json.dumps({
            f"{START}:{key}":{"delivered":True,"discord_delivered":True,"telegram_message_id":12,
                "discord_message_id":"13","telegram_delivered_at":now.isoformat(),
                "discord_delivered_at":now.isoformat()}}))
        return 0
    monkeypatch.setattr(fixture_competitions,"read",lambda *args:([],"test"))
    checks={}
    report=fixture_dispatch.tick(snapshot(at),at,tmp_path,checks,publish=publish,
                                 save=lambda _:None,cooldown=lambda _:None)
    assert report["edition"]=="form-minutes-targets"
    assert report["status"]=="fixture-published"
    assert fixture_dispatch.select(snapshot(at),at,tmp_path)[0] is None


def test_uncertain_or_exhausted_slot_does_not_replay_or_starve(tmp_path):
    at=eastern_at(START,10,15)
    (tmp_path/"deliveries.json").write_text(json.dumps({
        f"{START}:form-minutes-targets":{"telegram_send_pending":True}}))
    row,left,_=fixture_dispatch.select(snapshot(at),at,tmp_path)
    assert row[3]=="notebook-xg"
    assert any(r.get("reason")=="Delivery needs reconciliation" for r in left)
    row,left,_=fixture_dispatch.select(snapshot(at),at,tmp_path,
                                        checks={f"{START}:notebook-xg":{"attempts":3}})
    assert row is None
    assert any(r.get("reason")=="Retry limit for today" for r in left)


def test_backup_fdr_windows_do_not_replace_fpl_deadline():
    at=eastern_at(START,10)
    data=snapshot(at)
    plan=plan_cycle(data.events,data.fixtures,START,supplemental_kickoffs=[at,at])
    assert plan["match_counts"][str(START)]==0
    assert len(plan["supplemental_watch_windows"][str(START)])==1
    assert [w["deadline"] for w in plan["weeks"]]==["2026-12-12T08:30:00-05:00"]
    assert next(i for i in plan["items"] if i["number"]==4)["at"] != at.isoformat()


def test_busy_opening_matchday_allows_overdue_recovery(tmp_path):
    at=eastern_at(date(2026,12,12),12)
    row,remaining,_=fixture_dispatch.select(snapshot(at),at,tmp_path)
    assert row is not None
    assert row[1] <= at-timedelta(minutes=45)


def test_club_news_optional_and_value_append_to_the_same_number():
    at=eastern_at(START,10)
    data=snapshot(at)
    data.events[0]["is_next"]=True
    board={"caption":"FPL board #FPL #Vortex #GW15","facts":{}}
    assert enrich("thu-injuries",board,data,at,press=lambda *_:[])==board
    pressed=enrich("thu-injuries",board,data,at,press=lambda *_:[
        {"club":"ABC","news":"Player ruled out","url":"https://example.com/article"}])
    assert "verified, partial" in pressed["caption"]
    valued=enrich("wed-team-desk",board,data,at,value=lambda *_:{
        "formation":"3-4-3","cost":998,"captain":"Joe","vice":"Ian","total":62,
        "method":"MODEL xPTS","xi":["Joe","Ian"]})
    assert "Value Board" in valued["caption"] and "MODEL xPTS" in valued["caption"]
    assert valued["caption"].startswith(board["caption"])


def test_source_cache_and_withdrawn_competitions(tmp_path):
    at=eastern_at(START,10)
    data=snapshot(at)
    calls=[]
    def fetch(*args):
        calls.append(1)
        evergreen=dict(id="fixture",source_event_id="1",competition_code="UCL",start_utc=at.isoformat())
        return {"events":[{**evergreen,"status":"scheduled"},
                          {**evergreen,"status":"scheduled"},
                          {**evergreen,"id":"other","source_event_id":"2","status":"withdrawn"}],
                "coverage":"confirmed"}
    assert fixture_competitions.read(data,at,tmp_path,fetch=fetch)==([at],"confirmed")
    assert fixture_competitions.read(data,at+timedelta(hours=1),tmp_path,fetch=fetch)==([at],"confirmed")
    assert len(calls)==1


def test_due_fixture_without_dual_receipt_is_not_green(tmp_path, monkeypatch):
    at = eastern_at(START, 8, 13)
    monkeypatch.setattr(fixture_competitions, "read", lambda *args: ([], "test"))
    checks = {}
    report = fixture_dispatch.tick(snapshot(at), at, tmp_path, checks,
                                   publish=lambda *args: 0,
                                   save=lambda _: None, cooldown=lambda _: None)
    assert report["status"] == "fixture-held"
    assert report["new_posts"] == 0
    assert report["exit"] == 1
    assert next(iter(checks.values()))["status"] == "held"


def test_multiple_overdue_editions_remain_visible_for_next_heartbeat(tmp_path):
    at = eastern_at(START, 12, 15)
    chosen, pending, _ = fixture_dispatch.select(snapshot(at), at, tmp_path)
    assert chosen[3] == "form-minutes-targets"
    assert any(row["key"] == "notebook-xg" and row["status"] == "planned" for row in pending)
    assert any(row["key"] == "notebook-defcon" and row["status"] == "planned" for row in pending)
    assert not any(row.get("key") == chosen[3] for row in pending)


def test_missed_board_visible_after_close_and_recovered_next_day(tmp_path):
    from vortex.fixture_dispatch import pending_summary
    from datetime import timedelta
    evening = eastern_at(START+timedelta(days=1),4,10)
    selected,pending,_ = fixture_dispatch.select(snapshot(evening),evening,tmp_path)
    assert selected is None
    report = pending_summary(pending,evening)
    assert any(row["key"] == "notebook-opponent-exploit" for row in report["fixture_overdue"])
    assert report["next_due"]["trigger"] == eastern_at(START+timedelta(days=1),5).isoformat()
    morning = eastern_at(START+timedelta(days=1),10)
    selected,_,_ = fixture_dispatch.select(snapshot(morning),morning,tmp_path)
    assert selected is not None
    assert selected[3] == "form-minutes-targets"


def test_overdue_numbered_board_recovers_outside_nominal_grid(tmp_path, monkeypatch):
    # Reproduce the missed Tuesday 19:00 #7 board, without changing the
    # nominal plan or making any external transport calls.
    item = {"number": 7, "key": "notebook-opponent-exploit",
            "at": eastern_at(START, 19).isoformat(),
            "status": "planned", "gameweek": None}
    monkeypatch.setattr(fixture_dispatch, "plan_cycle", lambda *a, **kw: {"items": [item]})
    for day, hour, minute in [(START, 20, 10),
                              (START+timedelta(days=1), 2, 0),
                              (START+timedelta(days=1), 5, 0)]:
        at = eastern_at(day, hour, minute)
        chosen, _, _ = fixture_dispatch.select(snapshot(at), at, tmp_path)
        assert chosen is not None and chosen[3] == item["key"]
        assert chosen[4] > at
        with fixture_dispatch.release(item["key"], day, chosen[4]):
            assert fixture_dispatch.active_for(item["key"], at)
            assert not fixture_dispatch.active_for(item["key"], chosen[4])
    quiet = eastern_at(START+timedelta(days=1), 4, 30)
    chosen, pending, _ = fixture_dispatch.select(snapshot(quiet), quiet, tmp_path)
    assert chosen is None
    assert fixture_dispatch.pending_summary(pending, quiet)["next_due"]["trigger"] == (
        eastern_at(START+timedelta(days=1), 5).isoformat())
    # Confirmed or uncertain receipts must never be replayed on a new day.
    (tmp_path/"deliveries.json").write_text(json.dumps({
        f"{START}:{item['key']}": {"telegram_send_pending": True}}))
    at = eastern_at(START+timedelta(days=1), 5, 1)
    assert fixture_dispatch.select(snapshot(at), at, tmp_path)[0] is None


def test_protected_editorial_and_approved_slots_keep_existing_window():
    for number in (17, 21):
        key = fixture_dispatch.UPDATED_POSTS[number-1]
        assert fixture_dispatch.delivery_allowed(key, eastern_at(START, 7))
        assert not fixture_dispatch.delivery_allowed(key, eastern_at(START, 20))
        assert not fixture_dispatch.delivery_allowed(key, eastern_at(START, 5))
        assert not fixture_dispatch.delivery_allowed(key, eastern_at(START, 2))
    assert fixture_dispatch.delivery_allowed("notebook-opponent-exploit", eastern_at(START, 20))


def test_flexible_match_traffic_grace_then_retry(tmp_path, monkeypatch):
    day = date(2026, 12, 12)
    planned = eastern_at(day, 10)
    item = {"number": 7, "key": "notebook-opponent-exploit",
            "at": planned.isoformat(), "status": "planned", "gameweek": None}
    monkeypatch.setattr(fixture_dispatch, "plan_cycle", lambda *a, **kw: {"items": [item]})
    at = planned+timedelta(minutes=10)
    chosen, pending, _ = fixture_dispatch.select(snapshot(at), at, tmp_path)
    assert chosen is None
    assert fixture_dispatch.pending_summary(pending, at)["next_due"]["trigger"] == (
        planned+timedelta(minutes=45)).isoformat()
    at = planned+timedelta(minutes=45)
    assert fixture_dispatch.select(snapshot(at), at, tmp_path)[0][3] == item["key"]
    for n in (9, 10, 24, 31):
        assert fixture_dispatch.delivery_allowed(fixture_dispatch.UPDATED_POSTS[n-1],
                                                 eastern_at(START, 20, 30))


def test_tolerance_all_32_catalogue_identities(tmp_path, monkeypatch):
    # Isolate timing/spacing from source readiness using an officially settled prior round.
    original_snapshot = snapshot
    def settled_snapshot(at):
        source = original_snapshot(at)
        source.events.append({"id": 14, "finished": True, "data_checked": True,
                              "deadline_time": eastern_at(START-timedelta(days=4), 8).isoformat()})
        source.fixtures.append({"id": 1000, "event": 14, "finished": True,
                                "kickoff_time": eastern_at(START-timedelta(days=1), 15).isoformat()})
        return source
    day = START+timedelta(days=1)
    planned = eastern_at(day, 10)
    for number,key in enumerate(fixture_dispatch.UPDATED_POSTS,1):
        item = {"number":number,"key":key,"at":planned.isoformat(),
                "status":"planned","gameweek":None}
        monkeypatch.setattr(fixture_dispatch,"plan_cycle",lambda *a, **kw: {"items":[item]})
        early = number not in fixture_dispatch.EXACT_OR_DEADLINE
        for minutes in (-61,-60,-1,0,60,61):
            at=planned+timedelta(minutes=minutes)
            chosen,pending,_=fixture_dispatch.select(settled_snapshot(at),at,tmp_path,advance=True)
            if number in fixture_dispatch.ANCHORED or number in (9,10):
                assert chosen is None
            else:
                assert bool(chosen)==(minutes>=0 or (early and minutes>=-60)), (number,minutes,pending)
        if early:
            at=planned-timedelta(minutes=60)
            chosen,_,_=fixture_dispatch.select(settled_snapshot(at),at,tmp_path,advance=True,
                                               protected_at=at+timedelta(minutes=79))
            assert chosen is None
            chosen,_,_=fixture_dispatch.select(settled_snapshot(at),at,tmp_path,advance=True,
                                               protected_at=at+timedelta(minutes=80))
            assert chosen is not None


def test_early_tolerance_preserves_same_day_and_pending_receipt(tmp_path,monkeypatch):
    day=START+timedelta(days=1)
    planned=eastern_at(day,0,15)
    item={"number":8,"key":"notebook-chip-strategy","at":planned.isoformat(),
          "status":"planned","gameweek":None}
    monkeypatch.setattr(fixture_dispatch,"plan_cycle",lambda *a, **kw: {"items":[item]})
    at=eastern_at(START,23,45)
    assert fixture_dispatch.select(snapshot(at),at,tmp_path,advance=True)[0] is None
    at=eastern_at(day,0,1)
    assert fixture_dispatch.select(snapshot(at),at,tmp_path,advance=True)[0] is not None
    (tmp_path/"deliveries.json").write_text(json.dumps({
        f"{START}:{item['key']}":{"telegram_send_pending":True}}))
    assert fixture_dispatch.select(snapshot(at),at,tmp_path,advance=True)[0] is None


def test_tolerance_report_keeps_actual_nominal_and_receipt(tmp_path,monkeypatch):
    at=eastern_at(START,7,30)
    planned=eastern_at(START,8)
    item={"number":3,"key":"form-minutes-targets","at":planned.isoformat(),
          "status":"planned","gameweek":None}
    monkeypatch.setattr(fixture_dispatch,"plan_cycle",lambda *a, **kw: {"items":[item]})
    monkeypatch.setattr(fixture_competitions,"read",lambda *a:([],"test"))
    def publish(key,source,now,audit):
        audit["generated"]=True
        accepted=now+timedelta(minutes=5)
        (tmp_path/"deliveries.json").write_text(json.dumps({
            f"{START}:{key}":{"delivered":True,"discord_delivered":True,
            "telegram_message_id":12,"discord_message_id":"13",
            "telegram_delivered_at":accepted.isoformat(),"discord_delivered_at":accepted.isoformat()}}))
        return 0
    report=fixture_dispatch.tick(snapshot(at),at,tmp_path,{},publish=publish,
                               save=lambda _:None,cooldown=lambda _:None,advance=True)
    assert report["new_posts"]==report["posts_generated"]==1
    assert report["timing"]["scheduled_at"]==planned.isoformat()
    assert report["timing"]["delivery_offset_seconds"]==-1500
    assert report["timing"]["delivery_within_tolerance"]


@pytest.mark.parametrize("key,number,error", [
    ("fri-fixture-run", 26, "RequiredInput: Friday Fixture Watch needs the verified VORTEX player projection feed"),
    ("sun-suspension-watch", 31, "ValueError: Cannot uniquely verify Bruno Fernandes at MUN"),
])
def test_single_recovery_preserves_pending_receipts(tmp_path,monkeypatch,key,number,error):
    at = eastern_at(START,10,15)
    item = dict(key=key, number=number, status="planned", at=eastern_at(START,8).isoformat(),
                gameweek=None)
    monkeypatch.setattr(fixture_dispatch,"plan_cycle",lambda *a, **kw: {"items":[item]})
    attempt = dict(status="held", attempts=3, at=eastern_at(START,9).isoformat(),
                   error=error)
    def chosen(**changes):
        checks = {f"{START}:{key}":dict(attempt,**changes)}
        return fixture_dispatch.select(snapshot(at),at,tmp_path,checks=checks)[0]
    assert chosen()[3] == key
    assert chosen(attempts=4) is None
    assert chosen(error="TelegramDeliveryError") is None
    (tmp_path/"deliveries.json").write_text(json.dumps({f"{START}:{key}":{"telegram_send_pending":True}}))
    assert chosen() is None


def test_weekly_stats_waits_for_official_settlement_without_spending_retry(tmp_path, monkeypatch):
    day = date(2026, 12, 14)
    at = eastern_at(day, 19, 30)
    key = "daily_stats"
    item = dict(number=2, key=key, at=at.isoformat(), status="planned", gameweek=None)
    monkeypatch.setattr(fixture_dispatch, "plan_cycle", lambda *a, **kw: {"items": [item]})
    source = snapshot(at)
    checks = {f"{day}:{key}": dict(attempts=3, status="held",
              error="ValueError: No recent, officially settled match data; hold this week's stats")}
    chosen, remaining, _ = fixture_dispatch.select(source, at, tmp_path, checks=checks)
    assert chosen is None
    assert any("officially settled" in r.get("reason", "") for r in remaining)
    assert checks[f"{day}:{key}"]["attempts"] == 3
    source.events[0].update(finished=True, data_checked=True)
    for fixture in source.fixtures:
        fixture["finished"] = True
    chosen, _, _ = fixture_dispatch.select(source, at, tmp_path, checks=checks)
    assert chosen and chosen[3] == key
