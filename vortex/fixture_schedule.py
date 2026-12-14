"""Plan the fixed Telegram/Discord catalogue from official FPL fixture timestamps.

This module does not render or publish. The same pure planner is used by the
read-only operator preview and regression tests. All clocks are Eastern.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from .graphic_numbers import UPDATED_POSTS, updated_label, ACTIVE_UPDATED_NUMBERS, RETIRED_UPDATED_NUMBERS

EAST = ZoneInfo("America/New_York")
GAP = timedelta(minutes=45)
STEP = timedelta(minutes=15)
# Complete the already-open historical cycle before changing the accounting boundary.
SUNDAY_CUTOVER = date(2026, 12, 20)
OPEN, CLOSE = time(7), time(20)
HEAVY = 4
# Price warning reserves the dispatcher 46 minutes before its exact send.
# Reserve another 35 minutes for a protected board's bounded render pass.
BRIEFING_PRICE_HEADROOM = timedelta(minutes=81)
BRIEFING_NUMBERS = frozenset({17, 21, 31})

# Preferred local clock, by offset from Tuesday. The allocation, not this
# table, decides the actual send day/time. #11/#12/#28/#29/#31 are priority.
PREFERRED = {
    3:(0,8,0), 4:(0,10,0), 5:(0,12,0), 6:(0,15,0), 7:(0,19,0),
    8:(1,8,0), 15:(1,10,0), 13:(1,13,0), 16:(1,15,0), 30:(1,19,0),
    18:(2,8,0), 19:(2,10,0), 20:(2,12,0), 22:(2,15,0), 26:(2,16,45), 9:(1,19,0),
    23:(3,8,0), 24:(3,11,0), 25:(3,11,45), 21:(3,14,30),
    17:(3,16,0), 10:(2,19,0), 32:(5,7,45),
    1:(6,8,0), 27:(6,10,0), 14:(6,12,0), 2:(6,19,0),
}
PRE_DEADLINE = frozenset({9, 10, 17, 21, 24, 25, 31})
SOURCE = "https://fantasy.premierleague.com/api/fixtures/"


@dataclass(frozen=True)
class Week:
    number: int
    deadline: datetime
    first_kickoff: datetime
    last_kickoff: datetime
    complete: bool


@dataclass(frozen=True)
class Item:
    number: int
    at: datetime | None
    status: str
    note: str = ""
    gameweek: int | None = None
    edition: str = "weekly"

    def data(self):
        return {**asdict(self), "key": UPDATED_POSTS[self.number-1],
                "label": updated_label(UPDATED_POSTS[self.number-1]),
                "at": self.at.isoformat() if self.at else None}


def eastern_at(day: date, h: int, m: int = 0) -> datetime:
    return datetime.combine(day, time(h, m), EAST)


def cycle_start(now: datetime) -> date:
    if now.tzinfo is None:
        raise ValueError("A timezone-aware clock is required")
    local = now.astimezone(EAST).date()
    anchor = 6 if local >= SUNDAY_CUTOVER else 1
    return local - timedelta(days=(local.weekday()-anchor) % 7)


def cycle_end(start: date) -> date:
    end = start + timedelta(days=7)
    return min(end, SUNDAY_CUTOVER) if start < SUNDAY_CUTOVER else end


def clock(value):
    if not isinstance(value, str):
        raise ValueError("Official FPL time is missing")
    parsed = datetime.fromisoformat(value.replace("Z","+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Official FPL time must be timezone-aware")
    return parsed.astimezone(EAST)


def official_calendar(events, fixtures):
    deadlines = {}
    for row in events:
        number = row.get("id")
        if type(number) is not int or not 1 <= number <= 38 or number in deadlines:
            raise ValueError("Invalid or duplicate official gameweek")
        deadlines[number] = clock(row.get("deadline_time"))
    if not deadlines:
        raise ValueError("No official FPL deadlines")
    ids, days, games, tbd = set(), defaultdict(list), defaultdict(list), set()
    for row in fixtures:
        identity, number = row.get("id"), row.get("event")
        if type(identity) is not int or identity in ids:
            raise ValueError("Invalid or duplicate official fixture")
        ids.add(identity)
        stamp = row.get("kickoff_time")
        if stamp is None:
            if number is not None:
                tbd.add(number)
            continue
        when = clock(stamp)
        if number not in deadlines:
            raise ValueError("Dated fixture is missing its official gameweek")
        days[when.date()].append(when)
        games[number].append((when, row.get("finished") is True))
    if not games:
        raise ValueError("No dated official FPL fixtures")
    weeks = [Week(gw, deadlines[gw], min(t for t, _ in rows), max(t for t, _ in rows),
                  gw not in tbd and all(finished for _, finished in rows))
             for gw,rows in games.items()]
    return days, sorted(weeks,key=lambda w:w.deadline), tbd


def plan_cycle(events, fixtures, start, *, now=None, confirmed_sent=(),
               price_warnings=None, confirmed_news=None, transfer_items=(),
               early_odds_ready=None, include_oneoff=True, supplemental_kickoffs=(), spotlight_now=None):
    """Replan unsent items only. No forecast or claim is invented by the planner.

    confirmed_sent: actual receipt timestamps, keyed by (number, edition).
    confirmed_news: independently verified first availability for #21/#31.
    transfer_items: (stable batch ID, confirmed timestamp), already verified.
    early_odds_ready: observed market readiness keyed by target gameweek, not
    estimated from kickoff. Inputs from transports must be supplied by caller.
    """
    anchor = 6 if start >= SUNDAY_CUTOVER else 1
    if start.weekday() != anchor:
        raise ValueError("Invalid Eastern cycle boundary for schedule version")
    if now is not None and now.tzinfo is None:
        raise ValueError("A timezone-aware clock is required")
    now = now.astimezone(EAST) if now else eastern_at(start,7)
    days, weeks, tbd = official_calendar(events, fixtures)
    end = cycle_end(start)
    dates = [start + timedelta(days=i) for i in range((end-start).days)]
    # Preferred slots retain their weekday, not their old Tuesday-relative offset.
    def preferred_date(offset):
        return start + timedelta(days=(offset + 2) % 7 if anchor == 6 else offset)
    firsts = {wk.first_kickoff.date() for wk in weeks}
    supplemental = defaultdict(list)
    for at in supplemental_kickoffs:
        if at.tzinfo is None:
            raise ValueError("Supplemental kickoff must be timezone-aware")
        local = at.astimezone(EAST)
        if local not in days.get(local.date(),()) and local not in supplemental[local.date()]:
            supplemental[local.date()].append(local)
    counts = {day: len(days.get(day, ())) for day in dates}
    receipt_map = dict(confirmed_sent)
    reserved = [ts.astimezone(EAST) for ts in receipt_map.values()]
    regular = defaultdict(int)
    items = []
    blocked = []
    news = dict(confirmed_news or {})

    def available(t, ordinary, number):
        if not start <= t.date() < end or not OPEN <= t.time() <= CLOSE or t < now:
            return False
        if any(abs(t-r)<GAP for r in reserved):
            return False
        if not ordinary:
            return True
        matches = sorted([*days.get(t.date(), ()),*supplemental.get(t.date(),())])
        if matches:
            # Avoid the actual match blocks; give the opening slate extra room.
            lead = STEP*2 if t.date() in firsts else STEP
            if any(k-lead <= t < k+timedelta(hours=2,minutes=10) for k in matches):
                return False
        if counts[t.date()] >= HEAVY and regular[t.date()] >= (0 if t.date() in firsts else 1):
            return False
        return True

    grid = [eastern_at(day,7)+i*STEP for day in dates for i in range(52)]

    def add(number, target, *, edition="weekly", earliest=None, latest=None,
            ordinary=False, note="", week=None, exact=False):
        receipt_key = (number,edition)
        if number in BRIEFING_NUMBERS and week is not None:
            # A completed midweek briefing cannot close the next round.
            typed = (number,f"gw{week}")
            typed_in_cycle = any(n==number and e.startswith("gw") and
                start<=at.astimezone(EAST).date()<end for (n,e),at in receipt_map.items())
            if typed in receipt_map or typed_in_cycle:
                receipt_key = typed
        if receipt_key in receipt_map:
            receipt = receipt_map[receipt_key].astimezone(EAST)
            if start <= receipt.date() < end:
                items.append(Item(number, receipt, "sent", "", week, edition))
                if ordinary: regular[receipt.date()] += 1
                return
        earliest = earliest or eastern_at(start,7)
        latest = latest or eastern_at(end,7)
        slots = [t for t in ([target] if exact else grid)
                 if earliest <= t < latest and available(t,ordinary,number)]
        if slots:
            # Backfill to an earlier light day when the deadline or a heavy
            # kickoff day leaves no room; otherwise use next safe time.
            if not ordinary or target.date() not in counts or counts[target.date()] < HEAVY:
                after = [t for t in slots if t >= target]
            else:
                after = []
            t = min(after) if after else min(slots,key=lambda t:(abs(t-target),t))
            reserved.append(t)
            if ordinary: regular[t.date()] += 1
            items.append(Item(number,t,"planned",note,week,edition))
        else:
            items.append(Item(number,None,"held",note+"; no safe slot",week,edition))

    # #12 is permanently retired; no scheduled slot or evening reservation.
    items.append(Item(12,None,"retired","Price Watch retired by owner; keep historical ID"))

    within = [wk for wk in weeks if start <= wk.first_kickoff.date() < end]
    upcoming = [wk for wk in weeks if wk.deadline >= now]
    focus = next((wk for wk in within if wk.deadline >= now),
                 upcoming[0] if upcoming else None)
    final_cut = timedelta(hours=1)
    # Protect Final Odds for every applicable GW, including midweek rounds.
    for wk in [w for w in weeks if start <= w.deadline.date() < end]:
        edition = f"final-gw{wk.number}"
        stop = wk.deadline-final_cut
        if wk.number in tbd:
            items.append(Item(29,None,"held","Official kickoff incomplete",wk.number,edition))
            continue
        target = max(eastern_at(stop.date(),7),stop-GAP)
        if target >= stop:
            target = eastern_at(stop.date()-timedelta(days=1),19)
        add(29,target,edition=edition, earliest=stop-timedelta(hours=15),
            latest=stop,note="Final odds; at least 60 minutes before FPL deadline",week=wk.number)
    if not any(item.number==29 for item in items) and not early_odds_ready:
        items.append(Item(29,None,"event-driven","Await official FPL round and market readiness"))
    for wnum,stamp in sorted(dict(early_odds_ready or {}).items()):
        ready = stamp.astimezone(EAST) + timedelta(hours=4)
        wk = next((w for w in weeks if w.number==wnum),None)
        add(29,ready,edition=f"early-gw{wnum}",earliest=ready,
            latest=wk.deadline-final_cut if wk else eastern_at(end,7),
            note="Early odds; four hours after confirmed previous round",week=wnum)

    briefing_weeks = [wk for wk in weeks if start <= wk.deadline.date() < end
                      and wk.deadline > now] or ([focus] if focus else [])
    if briefing_weeks:
        for wk in briefing_weeks:
            before = wk.deadline
            reference = min(before.date()-timedelta(days=1),dates[-1])
            group = f"gw{wk.number}" if len(briefing_weeks) > 1 else "weekly"
            for number,h,m,lead,title in ((31,12,45,90,"Suspension Watch"),
                                          (21,13,45,150,"Injury & Availability / Press Roundup"),
                                          (17,15,0,105,"Decision Desk / Value Board")):
                available_at = news.get((number,wk.number), news.get(number))
                target = available_at.astimezone(EAST) if available_at else eastern_at(reference,h,m)
                # Keep normal confirmation on the intended day. Do not backdate
                # verified news simply because an official deadline moved.
                lower = available_at or max(eastern_at(start,7),eastern_at(reference,7))
                add(number,target,edition=group,earliest=lower,
                    latest=before-timedelta(minutes=lead),note=title,week=wk.number)
    else:
        for n in (21,17,31):
            items.append(Item(n,None,"held","No official next FPL deadline"))

    for day in dates:
        add(11,eastern_at(day,7),edition=day.isoformat(),earliest=eastern_at(day,7),
            latest=eastern_at(day,10),note="Confirmed price changes; only with official evidence")
    if not transfer_items:
        items.append(Item(28,None,"event-driven","Only confirmed transfers"))
    for ident, stamp in sorted(transfer_items,key=lambda row:row[1]):
        add(28,stamp.astimezone(EAST),edition=str(ident),earliest=stamp,
            note="Confirmed transfer batch")

    # These three approvals have isolated preparation or a fixed one-off;
    # reserve the published launch times before distributing movable boards.
    def decision_round():
        # Match FplSnapshot.gameweek(): use the earliest future official
        # deadline. is_next can lag a deadline rollover while matches are live.
        as_of = spotlight_now or now
        finished = {e["id"] for e in events if e.get("finished") is True}
        return next((w for w in weeks if w.deadline > as_of
                     and w.number not in finished), None)

    for number in (9,10,24):
        offset,h,m=PREFERRED[number]
        target=eastern_at(preferred_date(offset),h,m)
        if number == 24:
            # Weekly recurring board; the actual next round can change while
            # the rest of the cycle remains anchored to its original plan.
            spot = decision_round()
            if spot is None:
                items.append(Item(24,None,"held","Await official upcoming gameweek"))
            else:
                add(24,target,latest=spot.deadline-timedelta(minutes=95),
                    week=spot.number,note="Live Free Hit shortlist")
        elif timed_week := next((w for w in weeks if w.deadline>target),None):
            add(number,target,latest=timed_week.deadline-timedelta(hours=1),exact=True,
                week=timed_week.number,note="Approved timed edition")
        else:
            items.append(Item(number,None,"held","Official FPL deadline missing"))

    for number,(offset,h,m) in PREFERRED.items():
        if number in (9,10,17,21,24):
            continue
        if number == 25:
            radar = decision_round()
            if radar is None:
                items.append(Item(25,None,"held","Await official upcoming round"))
            else:
                add(25,eastern_at(preferred_date(offset),h,m),ordinary=True,
                    latest=radar.deadline-timedelta(minutes=95),week=radar.number,
                    note="Verified forecast or official transfer trends")
            continue
        target = eastern_at(preferred_date(offset),h,m)
        limit = focus.deadline if focus and number in PRE_DEADLINE else None
        add(number,target,ordinary=True,latest=limit,week=focus.number if limit else None)
    allocated = {i.number for i in items}
    if allocated - RETIRED_UPDATED_NUMBERS != ACTIVE_UPDATED_NUMBERS:
        raise ValueError("Missing edition in fixture scheduler")
    for i in items:
        if i.status == "held": blocked.append(i.number)
    return {
        "cycle_start": start.isoformat(), "timezone": EAST.key, "source": SOURCE,
        "match_counts": {d.isoformat(): counts[d] for d in dates},
        "supplemental_watch_windows": {d.isoformat():[t.isoformat() for t in sorted(ts)]
                                        for d,ts in supplemental.items() if d in dates},
        "first_kickoff_days": sorted(d.isoformat() for d in firsts if d in dates),
        "weeks": [{**asdict(w), "deadline": w.deadline.isoformat(),
                   "first_kickoff":w.first_kickoff.isoformat(),"last_kickoff":w.last_kickoff.isoformat()}
                  for w in weeks if w in within or w == focus],
        "held": sorted(set(blocked)), "unconfirmed_kickoffs": sorted(tbd),
        "items": [i.data() for i in sorted(items,key=lambda i:(i.at is None,i.at or now,i.number))],
    }


def received_from_journals(state):
    """Read existing delivery identities; only both positive receipts close an item."""
    from .syndication import load_journal
    by_key = {name:i for i,name in enumerate(UPDATED_POSTS,1)}
    state = Path(state)
    completed = {}

    def remember(key, at):
        if key not in completed or at > completed[key]:
            completed[key] = at

    def accepted(row):
        try:
            if any(row.get(flag) for flag in ("telegram_send_pending","discord_send_pending","telegram_album_pending","removed")):
                return None
            if all(row.get(k) is True and not isinstance(row[mid],bool) and int(row[mid])>0 for k,mid in (
                ("delivered","telegram_message_id"),("discord_delivered","discord_message_id"))):
                return max(clock(row[k]) for k in ("telegram_delivered_at","discord_delivered_at"))
        except (KeyError, TypeError, ValueError):
            return None
        return None

    for identity, row in load_journal(state/"deliveries.json").items():
        at = accepted(row)
        if at is None:
            continue
        fields = identity.split(":")
        if len(fields) >= 2 and fields[1] in by_key:
            number = by_key[fields[1]]
            remember((number,"weekly"),at)
            gw = row.get("gameweek")
            if number in BRIEFING_NUMBERS and type(gw) is int and 1<=gw<=38:
                remember((number,f"gw{gw}"),at)
        for flavor,n in (("confirmed",11),("warning",12)):
            if identity.startswith(f"daily-price-{flavor}-"):
                remember((n,at.date().isoformat()),at)
    for ident, row in load_journal(state/"deadline_market_receipts.json").items():
        at = accepted(row)
        parts = ident.split(":")
        if at is not None and len(parts)==4 and parts[0]=="market-vortex":
            remember((29,f"{parts[3]}-{parts[2].lower()}"),at)
    for ident,row in load_journal(state/"news_deliveries.json").items():
        at = accepted(row)
        if ident.startswith("rotation:") and at is not None:
            remember((13,"weekly"),at)
    return completed


def write_preview(snapshot, destination, *, now=None, start=None, **evidence):
    now = now or snapshot.fetched_at
    from .daily_price_data import _clock
    from .price_prediction_board import RequiredInput
    try:
        update, _ = _clock(snapshot, now)
    except (RequiredInput, AttributeError, TypeError):
        pass  # No authoritative clock, no advertised warning time.
    else:
        warning = (update-timedelta(hours=1)).astimezone(EAST)
        evidence.setdefault("price_warnings", {}).setdefault(warning.date(), warning)
    result = plan_cycle(snapshot.events, snapshot.fixtures,
                        start or cycle_start(now), now=now, **evidence)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_suffix(".tmp")
    temp.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    temp.replace(destination)
    return result


def main():
    parser=argparse.ArgumentParser(description="Read-only FPL fixture and Telegram posting calendar")
    parser.add_argument("--week-of", type=date.fromisoformat, help="Cycle start date (Sunday Eastern from 2026-12-20)")
    args=parser.parse_args()
    from .fpl import collect_snapshot
    snap=collect_snapshot()
    start=args.week_of or cycle_start(snap.fetched_at)
    print(json.dumps(plan_cycle(snap.events,snap.fixtures,start),indent=2))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
