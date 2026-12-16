"""Read-only weekly Telegram publication floor and dual-platform coverage."""
import argparse
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from .delivery_policy import telegram_only, complete as delivery_complete, uncertain as delivery_uncertain, discord_transport, required_platforms
from .fixture_schedule import EAST, GAP, SUNDAY_CUTOVER, cycle_start, cycle_end, received_from_journals, clock
from .graphic_numbers import UPDATED_POSTS, ACTIVE_UPDATED_NUMBERS, RETIRED_UPDATED_NUMBERS
from .syndication import load_journal


WEEKLY_TELEGRAM_MINIMUM = 32
PUBLICATION_LEDGERS = ("deliveries.json", "news_deliveries.json",
                       "deadline_market_receipts.json", "transferdesk_receipts.json")


def _number(ledger, identity):
    """Only the approved numbered series counts, not retired legacy routes."""
    if ledger == "deliveries.json":
        if identity.startswith("daily-price-confirmed-"):
            return 11
        fields = identity.split(":")
        if len(fields) >= 2 and fields[1] in UPDATED_POSTS:
            try:
                date.fromisoformat(fields[0])
            except ValueError:
                return None
            return UPDATED_POSTS.index(fields[1]) + 1
    elif ledger == "news_deliveries.json" and identity.startswith("rotation:"):
        return 13
    elif ledger == "deadline_market_receipts.json":
        if re.fullmatch(r"market-vortex:[^:]+:GW[0-9]+:(early|final)", identity):
            return 29
    elif ledger == "transferdesk_receipts.json" and identity.startswith("transfer-desk:"):
        return 28
    return None


def _positive_id(value):
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    try:
        number = int(value)
    except ValueError:
        return None
    return number if number > 0 else None


def _telegram_acceptance(row):
    """Count a complete edition, not a photo alone or an ambiguous API write."""
    if (row.get("delivered") is not True or row.get("removed") or
            row.get("telegram_send_pending") or row.get("telegram_album_pending")):
        return None
    message = _positive_id(row.get("telegram_message_id"))
    if message is None:
        return None
    ids = {message}
    if row.get("telegram_delivery_format") == "inline-photo-and-text":
        photo = _positive_id(row.get("telegram_photo_message_id"))
        text = _positive_id(row.get("telegram_text_message_id"))
        if photo is None or text is None or photo == text:
            return None
        ids.update((photo, text))
    try:
        stamp = clock(row["telegram_delivered_at"])
    except (KeyError, TypeError, ValueError):
        return None
    return stamp, ids


def telegram_publications(state, now):
    """Group album pages and receipt aliases; preserve original acceptance dates."""
    groups = defaultdict(list)
    for ledger in PUBLICATION_LEDGERS:
        for identity, row in load_journal(Path(state)/ledger).items():
            if not isinstance(row, dict):
                continue
            base = re.sub(r":page[0-9]+$", "", identity)
            number = _number(ledger, base)
            if number in ACTIVE_UPDATED_NUMBERS:
                groups[(ledger, base, number)].append(row)
    publications = []
    for (ledger, identity, number), rows in groups.items():
        accepted = [_telegram_acceptance(row) for row in rows]
        if not accepted or any(item is None for item in accepted):
            continue
        stamp = max(item[0] for item in accepted)
        if stamp > now:
            continue
        ids = set().union(*(item[1] for item in accepted))
        # Aliases can share a photo/text/album receipt. Merge overlapping
        # message IDs before filtering dates to avoid re-counting next week.
        publications.append({"number":number,"identity":identity,"at":stamp,"ids":ids})
    unique = []
    for item in sorted(publications, key=lambda row:(row["at"], row["identity"])):
        overlaps = [prior for prior in unique if prior["ids"] & item["ids"]]
        if overlaps:
            first = min([item, *overlaps], key=lambda row:(row["at"], row["identity"]))
            merged = {**first, "ids":set().union(item["ids"], *(prior["ids"] for prior in overlaps))}
            unique = [prior for prior in unique if prior not in overlaps]
            unique.append(merged)
        else:
            unique.append(item)
    return sorted(unique, key=lambda row:(row["at"],row["identity"]))


def weekly_telegram_floor(state, now, *, start=None):
    """The floor is measured by actual Telegram completion, independent of Discord."""
    if now.tzinfo is None:
        raise ValueError("Timezone-aware audit clock required")
    start = start or cycle_start(now)
    end = cycle_end(start)
    applicable = start >= SUNDAY_CUTOVER and start.weekday() == 6 and (end-start).days == 7
    closed = now.astimezone(EAST).date() >= end
    daily = {(start+timedelta(days=i)).isoformat(): [] for i in range((end-start).days)}
    for publication in telegram_publications(state, now):
        day = publication["at"].astimezone(EAST).date().isoformat()
        if day in daily:
            daily[day].append(publication["number"])
    count = sum(map(len,daily.values()))
    deficit = max(0,WEEKLY_TELEGRAM_MINIMUM-count)
    status = ("historical-or-transition" if not applicable else "met" if not deficit
              else "breached" if closed else "in-progress")
    categories = set(n for numbers in daily.values() for n in numbers)
    return {"cycle_start":start.isoformat(),"cycle_end_exclusive":end.isoformat(),
            "minimum":WEEKLY_TELEGRAM_MINIMUM,"confirmed":count,"remaining":deficit,
            "status":status,"closed":closed,"daily_numbers":daily,
            "missing_categories":sorted(ACTIVE_UPDATED_NUMBERS-categories)}


def print_floor(report):
    print(f"### Telegram weekly floor · {report['cycle_start']} ET")
    print(f"Confirmed publications: {report['confirmed']}/{report['minimum']} minimum; "
          f"remaining: {report['remaining']}; status: {report['status']}.")
    print("Unconfirmed categories: " + ", ".join(map(str,report["missing_categories"])))
    if report["status"] == "breached":
        print("::warning::Closed Sunday-Saturday cycle missed the 32-publication floor. "
              "Inspect failed/held/uncertain receipts; do not replay ambiguous writes.")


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
            "telegram_minimum": WEEKLY_TELEGRAM_MINIMUM,
            "timed_capacity_margin": len(times)-WEEKLY_TELEGRAM_MINIMUM,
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
            if (delivery_complete(row) and all(int(row[mid]) > 0 for _,mid,_ in required_platforms())):
                stamp = max(clock(row[field]) for _,_,field in required_platforms())
                if start <= stamp.date() < end and stamp <= now:
                    done.add(28)
        except (ValueError, KeyError, TypeError):
            continue
    return done & ACTIVE_UPDATED_NUMBERS


def summary(state, now):
    report = weekly_telegram_floor(state, now)
    print_floor(report)
    current = cycle_start(now)
    if current >= SUNDAY_CUTOVER + timedelta(days=7):
        print_floor(weekly_telegram_floor(state,now,start=current-timedelta(days=7)))
    done = coverage(state, now)
    destination = "on Telegram" if telegram_only() else "on both platforms"
    print(f"### Week from {cycle_start(now)} ET · {len(done)}/{len(ACTIVE_UPDATED_NUMBERS)} editions confirmed {destination}")
    # Categories and physical deliveries are different: daily #11 and early/final #29 repeat.
    print("Historical #12 is retired; distinct category coverage cannot be 32/32.")
    print("| ID | Edition | Receipt status |")
    print("|---|---|---|")
    for n, key in enumerate(UPDATED_POSTS, 1):
        status = "Retired" if n not in ACTIVE_UPDATED_NUMBERS else "Confirmed" if n in done else (
            "Awaiting event or receipt" if n in (11,28,29) else ("No Telegram receipt this cycle" if telegram_only() else "No dual receipt this cycle"))
        print(f"| {n} | {key} | {status} |")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--week-of",type=date.fromisoformat,
                        help="Audit a specific completed Sunday-Saturday cycle")
    parser.add_argument("--require-closed-floor",action="store_true",
                        help="Return nonzero if the selected or latest closed full week missed 32")
    args = parser.parse_args()
    now = datetime.now(EAST)
    state = Path("state")
    if args.week_of or args.require_closed_floor:
        start = args.week_of or (cycle_start(now)-timedelta(days=7))
        report = weekly_telegram_floor(state,now,start=start)
        print_floor(report)
        if args.require_closed_floor:
            return int(not report["closed"] or report["status"] != "met")
    else:
        summary(state,now)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
