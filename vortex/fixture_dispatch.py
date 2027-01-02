"""Route proven native numbered boards using official fixture windows."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from time import monotonic
import os
from pathlib import Path

from .delivery_policy import telegram_only, complete as delivery_complete, uncertain as delivery_uncertain, discord_transport, required_platforms
from .fixture_schedule import (EAST, STEP, OPEN, CLOSE, clock, cycle_start, cycle_end,
    eastern_at, official_calendar, plan_cycle, received_from_journals)
from .graphic_numbers import UPDATED_POSTS
from .queue_retry import failure_reason
from .syndication import load_journal
from .telegram_spacing import DeliveryDeferred
from .publishing_window import allowed, window_end, OPEN_MINUTE

# Retain their isolated preparation and publication paths until those paths
# have been moved as well. Alert lanes still run before ordinary fixture jobs.
ANCHORED = frozenset({11,12,13,28,29})
PRIORITY = {31:0, 21:1, 17:2}
LEAD = {9:60, 10:60, 31:90, 21:150, 17:105, 24:60, 25:60}
# Preserve the existing Press and Value Board windows. Prices and Odds
# have their own anchored dispatchers. Other editions still enforce their
# own source freshness, editorial deadlines and approved one-off dates.
PROTECTED = frozenset({17, 21})
MATCH_GRACE = timedelta(minutes=45)
TOLERANCE = timedelta(hours=1)
# Existing 35-minute production allowance plus 45-minute send gap.
EARLY_PRIORITY_RESERVE = timedelta(minutes=80)
EXACT_OR_DEADLINE = frozenset({9, 10, 24, *PRIORITY, *ANCHORED})


def early_eligible(number, item):
    return number not in EXACT_OR_DEADLINE and item.get("gameweek") is None

PROTECTED_KEYS = frozenset(UPDATED_POSTS[n-1] for n in PROTECTED)


def delivery_allowed(key, now):
    local = now.astimezone(EAST)
    return allowed(now) and (key not in PROTECTED_KEYS or OPEN <= local.time() < CLOSE)
_ACTIVE = ContextVar("active_fixture_release",default=None)


def enabled():
    return os.getenv("FPL_FIXTURE_LIVE", "").lower() == "true"


def live_enabled(now):
    if not enabled():
        return False
    starts = os.getenv("FPL_FIXTURE_LIVE_START")
    return not starts or now.astimezone(EAST) >= clock(starts)


@contextmanager
def release(key, day, cutoff):
    token = _ACTIVE.set((key,day,cutoff))
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def active_for(key, now):
    current = _ACTIVE.get()
    if current is None:
        return False
    local = now.astimezone(EAST)
    return (current[0] == key and local.date() == current[1] and
            delivery_allowed(key, now) and local < current[2])


def current_receipts(entries, day, key):
    prefix=f"{day}:{key}"
    return [row for ident,row in entries.items() if ident == prefix or ident.startswith(prefix+":")]


def claim(entries, start, today, key, *, gameweek=None, preparations=None):
    for delta in range((today-start).days + 1):
        day = start + timedelta(days=delta)
        record=(preparations or {}).get(f"{day}:{key}",{})
        for row in current_receipts(entries,day,key):
            # Only an explicit different round on a previous day is a new
            # edition. Never reuse today's immutable date-keyed identity.
            prior_gw = row.get("gameweek") or record.get("gw")
            if day != today and gameweek and prior_gw and prior_gw!=gameweek:
                continue
            if delivery_complete(row):
                return "done"
            if delivery_uncertain(row):
                return "uncertain"
            if row.get("delivered") or row.get("discord_delivered") or row.get("telegram_photo_message_id"):
                return "partial" if day == today else "uncertain"
    return None


def select(snapshot, now, state, *, evidence=None, checks=None, advance=False, protected_at=None):
    """Select at most one due item; absent data cannot enable the old queue."""
    local=now.astimezone(EAST)
    start=cycle_start(local)
    end=cycle_end(start)
    raw = load_journal(Path(state)/"deliveries.json")
    completed=received_from_journals(state)
    preparations=load_journal(Path(state)/"wednesday_prepared.json")
    evidence=evidence or {}
    checks=checks or {}
    if not timedelta(seconds=-2) <= now-snapshot.fetched_at <= timedelta(minutes=20):
        return None,[{"reason":"Official FPL snapshot stale"}],start
    days,weeks,tbd=official_calendar(snapshot.events,snapshot.fixtures)
    league_matches=days.get(local.date(),())
    cup_matches=[t.astimezone(EAST) for t in evidence.get("supplemental_kickoffs",())
                 if t.astimezone(EAST).date()==local.date()]
    matches = [*league_matches,*cup_matches]
    opening=any(w.first_kickoff.date()==local.date() for w in weeks)
    during=any(t-(STEP*2 if opening else STEP)<=local<t+timedelta(hours=2,minutes=10)
               for t in matches)
    # Plan against a stable weekly anchor. Using 'now' as the first valid grid
    # minute at every heartbeat can make a delayed cron chase the next slot.
    plan=plan_cycle(snapshot.events,snapshot.fixtures,start,confirmed_sent=completed,spotlight_now=local,**evidence)
    # Keep the planner's 07:00–20:00 nominal grid. Already-due editions
    # may catch up anywhere in the established transport window, without
    # crossing a receipt's calendar-day identity or an editorial deadline.
    cutoff=min(window_end(now), eastern_at(local.date()+timedelta(days=1),0))

    def regular_already(today):
        return any(n not in ANCHORED and n not in PRIORITY and at.date()==today
                   for (n,_),at in completed.items())
    remaining=[]
    candidates=[]
    due_items=[]
    priority_times = [clock(row["at"]) for row in plan["items"]
                      if row["number"] in PROTECTED and row.get("at")
                      and row.get("status") == "planned" and clock(row["at"]) > local]
    if protected_at is not None and protected_at > local:
        priority_times.append(protected_at)
    next_priority = min(priority_times, default=None)
    for item in plan["items"]:
        n=item["number"]
        if n in ANCHORED or item["status"]=="sent":
            continue
        key=item["key"]
        attempt = checks.get(f"{local.date()}:{key}",{})
        # The former projection requirement failed before rendering or sending.
        # Permit one official-only rebuild after that exact legacy failure.
        recovery = (key == "fri-fixture-run" and attempt.get("status") == "held"
                    and attempt.get("attempts") == 3 and attempt.get("error") ==
                    "RequiredInput: Friday Fixture Watch needs the verified VORTEX player projection feed")
        # Allow one rebuild after a pre-render player lookup failure.
        if key == "sun-suspension-watch":
            recovery = (attempt.get("status") == "held" and attempt.get("attempts") == 3
                        and str(attempt.get("error")).startswith("ValueError: Cannot uniquely verify "))
        # Official settlement is a source prerequisite, not a send attempt.
        # Reopen only a previously exhausted pre-render settlement failure.
        settlement_hold = (key == "daily_stats" and attempt.get("status") == "held"
                           and attempt.get("error") ==
                           "ValueError: No recent, officially settled match data; hold this week's stats")
        if attempt.get("attempts",0)>=3 and not recovery and not settlement_hold:
            remaining.append({**item,"reason":"Retry limit for today"})
            continue
        try:
            last=clock(attempt["at"]) if attempt.get("at") else None
        except ValueError:
            last=None
        if last and local-last<timedelta(minutes=20):
            remaining.append({**item,"reason":"Retry interval"})
            continue
        prior=claim(raw,start,local.date(),key,gameweek=item["gameweek"] if n in PRIORITY else None,
                    preparations=preparations)
        if prior in ("done","uncertain"):
            if prior=="uncertain":
                remaining.append({**item,"reason":"Delivery needs reconciliation"})
            continue
        if not item["at"]:
            remaining.append(item)
            continue
        planned=clock(item["at"])
        eligible = planned
        early = advance and early_eligible(n, item)
        if early:
            earliest = max(planned-TOLERANCE, eastern_at(planned.date(),0))
            if next_priority is None or next_priority-local >= EARLY_PRIORITY_RESERVE:
                eligible = earliest
        item = {**item, "eligible_at": eligible.isoformat(),
                "tolerance_end": (planned+TOLERANCE).isoformat() if early else None}
        deadline=min(cutoff,eastern_at(local.date(),20)) if n in PROTECTED else cutoff
        if item["gameweek"] is not None:
            wk=next((w for w in weeks if w.number==item["gameweek"]),None)
            if not wk or wk.number in tbd or wk.number!=snapshot.gameweek():
                remaining.append({**item,"reason":"Official gameweek changed or kickoff pending"})
                continue
            deadline=min(deadline,wk.deadline-timedelta(minutes=LEAD.get(n,0)))
        if item["gameweek"] is not None and local >= wk.deadline-timedelta(minutes=LEAD.get(n,0)):
            remaining.append({**item,"reason":"Editorial deadline passed"})
            continue
        if eligible > local:
            remaining.append(item)
            continue
        if not delivery_allowed(key, now) or local >= deadline:
            remaining.append({**item,"reason":"Publishing window closed"})
            continue
        if prior!="partial" and n not in PRIORITY and local-planned < MATCH_GRACE and (
                during or (len(league_matches)>=4 and (opening or regular_already(local.date())))):
            remaining.append({**item,"reason":"Requeue after match traffic"})
            continue
        if n in (24,25) and next_priority is not None and next_priority-local < EARLY_PRIORITY_RESERVE:
            remaining.append({**item,"reason":"Reserve protected publication headroom"})
            continue
        if key == "daily_stats" and prior != "partial":
            manifest = load_journal(Path(state)/"weekly_stats.json")
            if not manifest.get(f"{local.date()}:{key}"):
                from .weekly_stats import recent_settled_round
                try:
                    recent_settled_round(snapshot, now)
                except ValueError as exc:
                    remaining.append({**item, "reason": str(exc)})
                    continue
        if n in (9,10):
            from .chip_pitch_delivery import prepared_for
            if not prepared_for(key,now,Path(state)):
                remaining.append({**item,"reason":"Waiting for original WC/FH pitch preparation"})
                continue
        candidate = (PRIORITY.get(n,3),planned,n,key,deadline)
        candidates.append(candidate)
        due_items.append((candidate,item))

    chosen = min(candidates,default=None)
    # Report every eligible edition that was not selected, so the next
    # heartbeat can wake after the shared cooldown without waiting for cron.
    remaining.extend(item for candidate,item in due_items if candidate != chosen)
    return chosen,remaining,end


def protected_slots_clear(snapshot,now,state):
    """A flexible recovery must not steal protected deadline headroom."""
    if not timedelta(seconds=-2) <= now-snapshot.fetched_at <= timedelta(minutes=20):
        return False
    state = Path(state)
    chosen, remaining, _ = select(snapshot,now,state,
        checks=load_journal(state/"fixture_dispatch_attempts.json"),advance=False)
    protected = set(PRIORITY) | {9,10,24,25}
    if chosen and chosen[2] in protected:
        return False
    for row in remaining:
        if row.get("number") in protected and row.get("status")=="planned" and row.get("at"):
            if timedelta(minutes=-45) < clock(row["at"])-now < EARLY_PRIORITY_RESERVE:
                return False
    return True


def pending_summary(pending, now):
    """Expose the outstanding numbered queue even when no send is eligible."""
    local = now.astimezone(EAST)
    overdue = []
    candidates = []
    for item in pending:
        if item.get("status") != "planned" or not item.get("at"):
            continue
        planned = clock(item["at"])
        reason = item.get("reason")
        if planned <= local:
            overdue.append({"number":item["number"], "key":item["key"],
                            "at":item["at"], "reason":reason or "Awaiting next eligible send"})
        if reason not in (None, "Publishing window closed", "Retry interval", "Retry limit for today", "Requeue after match traffic"):
            continue
        eligible = clock(item["eligible_at"]) if item.get("eligible_at") else planned
        target = max(eligible, local+timedelta(minutes=1))
        if reason == "Retry interval":
            target = max(target, local+timedelta(minutes=20))
        elif reason == "Requeue after match traffic":
            target = max(target, planned+MATCH_GRACE)
        if item["number"] in PROTECTED:
            if reason == "Retry limit for today" or target.time() >= CLOSE:
                target = eastern_at(target.date()+timedelta(days=1), OPEN.hour, OPEN.minute)
            elif target.time() < OPEN:
                target = eastern_at(target.date(), OPEN.hour, OPEN.minute)
        else:
            hour, minute = divmod(OPEN_MINUTE, 60)
            if reason == "Retry limit for today":
                target = max(target, eastern_at(local.date()+timedelta(days=1), hour, minute))
            if not allowed(target):
                target = eastern_at(target.date(), hour, minute)
        if target.date() < cycle_end(cycle_start(local)):
            candidates.append((target, item["key"]))
    report = {"fixture_pending":pending, "fixture_pending_count":len(pending),
              "fixture_overdue":overdue}
    if candidates:
        target, key = min(candidates)
        report["next_due"] = {"post":key,"trigger":target.isoformat()}
    return report


def tick(snapshot, now, state, checks, *, publish, save, cooldown, advance=False, protected_at=None):
    """Use the existing publisher, never a standalone send or stale fallback."""
    from .fixture_competitions import read
    fixture_times, coverage = read(snapshot,now,state)
    from .fixture_schedule import write_preview
    try:
        write_preview(snapshot,Path(state).parent/"output"/"fixture-plan.json",now=now,
                      supplemental_kickoffs=fixture_times,confirmed_sent=received_from_journals(state))
    except (RuntimeError,ValueError,TypeError,KeyError,OSError) as exc:
        print("Fixture dispatch preview held: "+failure_reason(exc))
    chosen,remaining,_=select(snapshot,now,state,checks=checks,
                              evidence={"supplemental_kickoffs":fixture_times},
                              advance=advance, protected_at=protected_at)
    base={"at":now.isoformat(),"queue_enumerated":True,
          "new_posts":0,"posts_processed":0,"pending":remaining,"fixture_coverage":coverage,
          **pending_summary(remaining,now)}
    if not chosen:
        return {"status":"fixture-queue-clear",**base}
    if until:=cooldown(now):
        return {"status":"fixture-spacing",**base,"next_due":{"trigger":until.isoformat()}}
    _,planned,number,key,deadline=chosen
    started = monotonic()
    timing = {"scheduled_at":planned.isoformat(),
              "dispatch_started_at":now.isoformat(),
              "start_offset_seconds":round((now-planned).total_seconds(),3)}
    receipts=Path(state)/"deliveries.json"
    day=now.astimezone(EAST).date()
    retry=f"{day}:{key}"
    attempts=checks.get(retry,{}).get("attempts",0)
    audit={}
    try:
        from .publishing_window import before_cutoff
        with release(key,day,deadline),before_cutoff(deadline):
            status=publish(key,snapshot,now,audit)
    except DeliveryDeferred as exc:
        return {"status":"fixture-spacing",**base,"next_due":{"trigger":exc.until.isoformat()}}
    except (RuntimeError, ValueError, OSError, KeyError, TypeError) as exc:
        status=1
        audit["error"]=failure_reason(exc)
    rows=current_receipts(load_journal(receipts),day,key)
    done=any(delivery_complete(r) for r in rows)
    timing["dispatch_elapsed_seconds"] = round(monotonic()-started,3)
    timing["dispatch_finished_at"] = datetime.now(timezone.utc).isoformat()
    for _, _, field in required_platforms():
        stamps = []
        for row in rows:
            try:
                stamps.append(clock(row.get(field)))
            except (ValueError, TypeError):
                continue
        if stamps:
            accepted = max(stamps)
            timing[field] = accepted.isoformat()
            if field == "telegram_delivered_at":
                timing["delivery_offset_seconds"] = round((accepted-planned).total_seconds(),3)
                timing["delivery_within_tolerance"] = abs(accepted-planned) <= TOLERANCE
    checks[retry]={"attempts":attempts+1,"at":now.isoformat(),"timing":timing,
                   "status":"sent" if done else "held",
                   "error":audit.get("error") or (("No Telegram receipt" if telegram_only() else "No dual receipt") if not done else None)}
    save(checks)
    if not done:
        remaining = [*remaining, {"number":number,"key":key,"label":f"{number}/32",
                                 "at":planned.isoformat(),"status":"planned",
                                 "reason":"Retry interval" if attempts+1<3 else "Retry limit for today"}]
    return {**base, **pending_summary(remaining,now),
            "pending":remaining,"status":"fixture-published" if done else "fixture-held",
            "edition":key,"number":number,"posts_processed":1,"new_posts":int(done),
            "posts_failed":int(not done),"posts_generated":int(bool(audit.get("generated"))),
            "timing":timing,"reason":checks[retry]["error"],"exit":int(not done)}
