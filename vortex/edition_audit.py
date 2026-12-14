"""Show actual Telegram and Discord receipt coverage in GitHub Actions."""
from datetime import date, datetime, timedelta
from pathlib import Path
from .fixture_schedule import EAST, GAP, SUNDAY_CUTOVER, cycle_start, cycle_end, received_from_journals, clock
from .graphic_numbers import UPDATED_POSTS, ACTIVE_UPDATED_NUMBERS, RETIRED_UPDATED_NUMBERS
from .syndication import load_journal


def next_full_cycle(now):
    """Skip the short migration cycle when auditing a full Sunday week."""
    return max(SUNDAY_CUTOVER, cycle_end(cycle_start(now)))


def reconcile_plan(plan):
    """Read-only structural audit; planned slots are not delivery receipts."""
    start = date.fromisoformat(plan["cycle_start"])
    end = cycle_end(start)
    days = [start + timedelta(days=i) for i in range((end-start).days)]
    rows = plan["items"]
    identities = [(row["number"], row["edition"]) for row in rows]
    if len(identities) != len(set(identities)):
        raise ValueError("Duplicate planned edition identity")
    if {row["number"] for row in rows if row["status"] != "retired"} != ACTIVE_UPDATED_NUMBERS:
        raise ValueError("Active catalogue mismatch")
    if {row["number"] for row in rows if row["status"] == "retired"} != RETIRED_UPDATED_NUMBERS:
        raise ValueError("Retired catalogue mismatch")
    daily = {day.isoformat(): [] for day in days}
    times = []
    conditional, held = [], []
    for row in rows:
        status = row["status"]
        if status == "retired":
            if row["at"] is not None:
                raise ValueError("Retired edition has a send slot")
            continue
        if status in ("planned", "sent"):
            stamp = clock(row["at"])
            if not start <= stamp.date() < end:
                raise ValueError("Publication outside cycle")
            daily[stamp.date().isoformat()].append(row["number"])
            if status == "planned":
                times.append(stamp)
        elif status == "held":
            held.append({"number": row["number"], "edition": row["edition"], "reason": row["note"]})
        elif status == "event-driven":
            conditional.append({"number": row["number"], "edition": row["edition"], "reason": row["note"]})
        else:
            raise ValueError("Unknown planner status: " + status)
    times.sort()
    if any(b-a < GAP for a,b in zip(times,times[1:])):
        raise ValueError("Planned publication spacing violated")
    return {"cycle_start": start.isoformat(), "cycle_end_exclusive": end.isoformat(),
            "days": len(days), "active_categories": len(ACTIVE_UPDATED_NUMBERS),
            "retired_numbers": sorted(RETIRED_UPDATED_NUMBERS),
            "timed_slots": len(times), "daily_numbers": daily,
            "event_driven": conditional, "held": held,
            "guaranteed_delivery": False}


def coverage(state, now):
    start = cycle_start(now)
    end = cycle_end(start)
    done = {n for (n, _), stamp in received_from_journals(state).items()
            if start <= stamp.astimezone(EAST).date() < end and stamp <= now}
    for key, row in load_journal(state/"transferdesk_receipts.json").items():
        if not key.startswith("transfer-desk:"):
            continue
        try:
            if (row.get("delivered") and row.get("discord_delivered")
                    and int(row["telegram_message_id"]) > 0 and int(row["discord_message_id"]) > 0):
                stamp = max(clock(row[k]) for k in ("telegram_delivered_at","discord_delivered_at"))
                if start <= stamp.date() < end and stamp <= now:
                    done.add(28)
        except (ValueError, KeyError, TypeError):
            continue
    return done & ACTIVE_UPDATED_NUMBERS


def summary(state, now):
    done = coverage(state, now)
    print(f"### Week from {cycle_start(now)} ET · {len(done)}/{len(ACTIVE_UPDATED_NUMBERS)} editions confirmed on both platforms")
    # Categories and physical deliveries are different: daily #11 and early/final #29 repeat.
    print("Historical #12 is retired; distinct category coverage cannot be 32/32.")
    print("| ID | Edition | Receipt status |")
    print("|---|---|---|")
    for n, key in enumerate(UPDATED_POSTS, 1):
        status = "Retired" if n not in ACTIVE_UPDATED_NUMBERS else "Confirmed" if n in done else (
            "Awaiting event or receipt" if n in (11,28,29) else "No dual receipt this cycle")
        print(f"| {n} | {key} | {status} |")


if __name__ == "__main__":
    summary(Path("state"), datetime.now(EAST))
