from datetime import date, datetime, timedelta

import pytest

from vortex.fixture_schedule import EAST, GAP, cycle_start, eastern_at, plan_cycle

START = date(2026,12,8)


def fixtures(deadline=None):
    deadline = deadline or eastern_at(date(2026,12,12),8,30)
    slate = {date(2026,12,12):[10,10,10,12],date(2026,12,13):[9,9,9,11,14],
             date(2026,12,14):[15]}
    matches=[]
    for day, hours in slate.items():
        for hour in hours:
            matches.append({"id":len(matches)+1,"event":15,"kickoff_time":eastern_at(day,hour).isoformat()})
    return [{"id":15,"deadline_time":deadline.isoformat()}],matches


def place(plan,n,edition=None):
    return next(row for row in plan["items"] if row["number"] == n and
                (edition is None or edition == row["edition"]))


def test_week_includes_all_ids_and_no_unconfirmed_transfer():
    plan = plan_cycle(*fixtures(),START)
    assert {row["number"] for row in plan["items"]} == set(range(1,33))
    assert all(row["label"]==f'{row["number"]}/32' for row in plan["items"])
    assert plan["match_counts"]["2026-12-12"] == 4
    assert plan["match_counts"]["2026-12-13"] == 5
    assert plan["match_counts"]["2026-12-14"] == 1
    assert place(plan,25)["status"] == "planned"
    assert place(plan,28)["status"] == "event-driven"
    assert place(plan,29)["at"] == "2026-12-12T07:00:00-05:00"
    assert place(plan,11,"2026-12-12")["at"] == "2026-12-12T07:45:00-05:00"
    assert place(plan,32)["at"] == "2026-12-13T07:45:00-05:00"
    assert place(plan,2)["at"] == "2026-12-14T19:00:00-05:00"
    assert [row["number"] for row in plan["items"] if row["at"] and "2026-12-12" in row["at"]] == [29,11]
    assert len([row for row in plan["items"] if row["number"] == 11 and row["at"]]) == 7


def test_pushing_regular_for_confirmed_news_and_transfers_does_not_renumber():
    before = plan_cycle(*fixtures(),START)
    at = eastern_at(START,10)
    after = plan_cycle(*fixtures(),START,transfer_items=[("1",at)],
                       confirmed_news={21:eastern_at(START,12),31:eastern_at(START,14)})
    assert place(after,28,"1")["at"] == at.isoformat()
    assert place(after,4)["at"] > place(before,4)["at"]
    assert place(after,4)["label"] == "4/32"
    assert place(after,21)["at"] == eastern_at(START,12).isoformat()
    slots = [datetime.fromisoformat(row["at"]) for row in after["items"] if row["at"]]
    assert all(b-a >= GAP for a,b in zip(slots,slots[1:]))


def test_moved_four_match_opening_slate_does_not_allow_ordinary_posting():
    events,matches=fixtures()
    for row in matches[:4]:
        row["kickoff_time"]=eastern_at(START,10).isoformat()
    events[0]["deadline_time"]=eastern_at(START,8,30).isoformat()
    result=plan_cycle(events,matches,START)
    assert result["first_kickoff_days"] == [START.isoformat()]
    assert result["match_counts"][START.isoformat()] == 4
    actual = [row["number"] for row in result["items"] if (row["at"] or "").startswith(str(START))]
    assert set(actual) <= {11,12,29,31,21,17,28}
    assert place(result,3)["at"] and not place(result,3)["at"].startswith(str(START))


def test_early_market_slot_waits_for_witnessed_round_close_and_night():
    events,matches=fixtures()
    got=plan_cycle(events,matches,START,early_odds_ready={15:eastern_at(START,18)})
    early=place(got,29,"early-gw15")
    assert early["at"] == "2026-12-09T07:00:00-05:00"
    assert place(got,29,"final-gw15")["at"] == "2026-12-12T07:00:00-05:00"


def test_retired_warning_never_reserves_and_receipt_prevents_same_edition_resend():
    exact=eastern_at(START,18)
    delivered=eastern_at(START,9)
    plan=plan_cycle(*fixtures(),START,price_warnings={START:exact},
                    confirmed_sent={(3,"weekly"):delivered})
    assert place(plan,12)["at"] is None
    assert place(plan,12)["status"] == "retired"
    assert place(plan,3)["status"] == "sent"
    assert place(plan,3)["at"] == delivered.isoformat()
    assert sum(row["number"] == 3 for row in plan["items"]) == 1
    assert sum(row["number"] == 12 for row in plan["items"]) == 1


def test_bad_duplicate_fixture_and_naive_clock_fail_closed():
    events,matches=fixtures()
    with pytest.raises(ValueError,match="duplicate official fixture"):
        plan_cycle(events,matches+matches[:1],START)
    with pytest.raises(ValueError,match="timezone-aware"):
        cycle_start(datetime(2026,12,8))
    with pytest.raises(ValueError,match="timezone-aware"):
        plan_cycle(events,matches,START,now=datetime(2026,12,8))


def test_eastern_clock_tracks_daylight_saving_and_week_begins_tuesday():
    winter = eastern_at(START,7)
    summer = eastern_at(date(2027,7,6),7)
    assert winter.utcoffset() == timedelta(hours=-5)
    assert summer.utcoffset() == timedelta(hours=-4)
    assert cycle_start(eastern_at(date(2026,12,14),19)) == START
    assert cycle_start(eastern_at(date(2026,12,15),7)) == START + timedelta(days=7)


def test_incomplete_official_kickoff_does_not_make_final_odds_sendable():
    events,matches=fixtures()
    matches[-1]["kickoff_time"]=None
    plan=plan_cycle(events,matches,START)
    assert 15 in plan["unconfirmed_kickoffs"]
    assert place(plan,29)["status"] == "held"


def test_midweek_and_weekend_each_get_distinct_priority_round():
    events, matches = fixtures()
    events.append({"id":14,"deadline_time":eastern_at(date(2026,12,9),13,30).isoformat()})
    matches.append({"id":54,"event":14,"kickoff_time":eastern_at(date(2026,12,9),15).isoformat()})
    plan = plan_cycle(events,matches,START)
    for number in (17,21,29,31):
        upcoming = {i["gameweek"] for i in plan["items"] if i["number"]==number}
        assert upcoming == {14,15}


def test_shadow_ingests_real_dual_receipts_not_partial_or_fake(tmp_path):
    import json
    from vortex.fixture_schedule import received_from_journals
    at = eastern_at(START,10).isoformat()
    full = {"delivered":True, "discord_delivered":True, "telegram_message_id":1,
            "discord_message_id":"2", "telegram_delivered_at":at,"discord_delivered_at":at}
    (tmp_path/"deliveries.json").write_text(json.dumps({
        f"{START}:notebook-xg":full,
        f"{START}:notebook-defcon":{**full,"discord_delivered":False},
        f"{START}:notebook-game-state":{**full,"discord_message_id":"0"},
        "daily-price-warning-20261208T2300Z":full,
    }))
    assert set(received_from_journals(tmp_path)) == {(4,"weekly"),(12,str(START))}


def test_protected_value_board_avoids_price_reservation_after_late_press():
    # Dec 11 production: a late press receipt moved Value to 17:15,
    # one minute after the price lane reserved the dispatcher at 17:14.
    day = date(2026, 12, 11)
    warning = eastern_at(day, 18)
    receipts = {(21, "weekly"): eastern_at(day, 16, 30),
                (31, "weekly"): eastern_at(day, 12, 45),
                (26, "weekly"): eastern_at(day, 15, 45)}
    plan = plan_cycle(*fixtures(), START, confirmed_sent=receipts,
                      price_warnings={day: warning})
    value = datetime.fromisoformat(place(plan, 17)["at"])
    assert place(plan,12)["status"] == "retired"
    assert value < eastern_at(date(2026, 12, 12), 8, 30) - timedelta(minutes=105)
    assert place(plan, 12)["at"] is None
    assert place(plan, 21)["status"] == "sent"



def test_early_saturday_deadline_keeps_both_chip_pitches_and_final_odds():
    plan = plan_cycle(*fixtures(deadline=eastern_at(date(2026,12,12),6)),START)
    assert place(plan,9)["at"] == "2026-12-09T19:00:00-05:00"
    assert place(plan,10)["at"] == "2026-12-10T19:00:00-05:00"
    assert place(plan,29)["at"] == "2026-12-11T19:00:00-05:00"
    assert all(place(plan,n)["status"] == "planned" for n in (9,10,29))


def test_sunday_cutover_and_historical_transition():
    from vortex.fixture_schedule import cycle_end
    assert cycle_start(eastern_at(date(2026,12,19),23)) == date(2026,12,15)
    assert cycle_end(date(2026,12,15)) == date(2026,12,20)
    assert cycle_start(eastern_at(date(2026,12,20),0)) == date(2026,12,20)
    assert cycle_start(eastern_at(date(2026,12,26),23)) == date(2026,12,20)
    assert cycle_start(eastern_at(date(2026,12,27),0)) == date(2026,12,27)
    assert cycle_end(date(2026,12,20)) == date(2026,12,27)
    start = date(2026,12,20)
    deadline = eastern_at(date(2026,12,26),8,30)
    events = [{"id":17,"deadline_time":deadline.isoformat(),"is_next":True}]
    matches = [{"id":i+1,"event":17,"kickoff_time":eastern_at(date(2026,12,26),10+i).isoformat()} for i in range(4)]
    plan = plan_cycle(events,matches,start)
    assert list(plan["match_counts"]) == [(start+timedelta(days=i)).isoformat() for i in range(7)]
    assert place(plan,12)["status"] == "retired"
    assert place(plan,9)["at"] == "2026-12-23T19:00:00-05:00"
    assert place(plan,10)["at"] == "2026-12-24T19:00:00-05:00"
    times = [datetime.fromisoformat(x["at"]) for x in plan["items"] if x["at"]]
    assert all(start <= x.date() < start+timedelta(days=7) for x in times)
    assert all(b-a >= GAP for a,b in zip(times,times[1:]))


def test_full_sunday_preview_and_live_planner_use_future_official_deadline():
    from vortex.edition_audit import next_full_cycle, reconcile_plan
    start = next_full_cycle(eastern_at(date(2026,12,14),9))
    assert start == date(2026,12,20)
    deadline = eastern_at(date(2026,12,26),8,30)
    events = [{"id":16,"deadline_time":eastern_at(date(2026,12,19),6).isoformat(),"is_next":True},
              {"id":17,"deadline_time":deadline.isoformat(),"is_next":False}]
    matches = [{"id":1,"event":16,"kickoff_time":eastern_at(date(2026,12,19),10).isoformat()}]
    matches += [{"id":i+2,"event":17,"kickoff_time":eastern_at(date(2026,12,26),10+i).isoformat()} for i in range(4)]
    preview = plan_cycle(events,matches,start)
    assert all(place(preview,n)["gameweek"] == 17 and place(preview,n)["status"] == "planned" for n in (24,25))
    live = plan_cycle(events,matches,start,spotlight_now=eastern_at(start,8))
    assert all(place(live,n)["status"] == "planned" and place(live,n)["gameweek"] == 17 for n in (24,25))
    report = reconcile_plan(preview)
    assert report["days"] == 7 and report["active_categories"] == 31
    assert report["retired_numbers"] == [12]
    assert report["timed_slots"] == 36
    assert [row["number"] for row in report["event_driven"]] == [28]
    assert not report["held"] and not report["guaranteed_delivery"]
    assert sum(map(len,report["daily_numbers"].values())) == report["timed_slots"]
    assert next_full_cycle(eastern_at(date(2026,12,19),12)) == start
    assert next_full_cycle(eastern_at(date(2026,12,20),12)) == date(2026,12,27)


def test_plan_audit_rejects_duplicate_identity():
    from vortex.edition_audit import reconcile_plan
    plan = plan_cycle(*fixtures(),START)
    plan["items"].append(dict(plan["items"][0]))
    with pytest.raises(ValueError,match="Duplicate planned"):
        reconcile_plan(plan)
