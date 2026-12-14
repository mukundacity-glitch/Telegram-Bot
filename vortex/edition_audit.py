"""Show actual Telegram and Discord receipt coverage in GitHub Actions."""
from datetime import datetime, timedelta
from pathlib import Path
from .fixture_schedule import EAST, cycle_start, cycle_end, received_from_journals, clock
from .graphic_numbers import UPDATED_POSTS, ACTIVE_UPDATED_NUMBERS
from .syndication import load_journal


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
