"""Reserve the one-hour FPL warning without weakening any transport checks."""
from datetime import timedelta, timezone
import os

from .daily_price_data import _clock
from .price_prediction_board import RequiredInput
from .publishing_window import ZONE, allowed

WARNING_LEAD = timedelta(hours=1)
PREPARE_LEAD = timedelta(minutes=10)
RESERVE = timedelta(minutes=46)  # Leave a full 45-minute gap before the target minute.
WARNING_WINDOW = timedelta(minutes=1)
# Keep the scheduled time unchanged; let the next delayed heartbeat recover an unsent board.
CONFIRMED_WINDOW = timedelta(hours=3)


def confirmed_window(now):
    """Keep 07:00 preferred; recover the same verified date until 18:00 ET."""
    from .fixture_dispatch import live_enabled
    return timedelta(hours=11) if live_enabled(now) else CONFIRMED_WINDOW


def enabled():
    return os.getenv("FPL_NEW_DAILY_PRICES_ENABLED", "").lower() == "true"


def phase(snapshot, now):
    """Return a preparation/reservation/publication opportunity, or None."""
    local = now.astimezone(ZONE)
    from .fixture_dispatch import live_enabled
    morning = local.replace(hour=7 if live_enabled(now) else 5, minute=0, second=0, microsecond=0)
    if morning-timedelta(minutes=10) <= local < morning:
        return "confirmed-prepare", morning
    if morning <= local < morning+confirmed_window(now):
        return "confirmed", morning
    # #12 is retired. No warning preparation, reservation or send.
    return None


def tick(snapshot, now, *, root, clock, prepare, publish, cooldown):
    """The main scheduler runs protected press first, then tries the price lane."""
    opportunity = phase(snapshot, now)
    if not opportunity:
        return None
    mode, next_at = opportunity
    kind = mode.split("-")[0]
    if mode == "reserve":
        result = {"status": "reserved"}
    elif mode.endswith("-prepare"):
        try:
            result = prepare(kind, snapshot, now, root=root)
        except (ValueError, KeyError, TypeError, RuntimeError, OSError) as exc:
            from .queue_retry import failure_reason
            result = {"status": "held", "reason": failure_reason(exc)}
    else:
        current = clock()
        if not allowed(current):
            return None
        if cooldown(current):
            if kind == "confirmed":
                return None
            result = {"status": "held", "reason": "shared send cooldown"}
        else:
            if kind == "confirmed" and current >= next_at+CONFIRMED_WINDOW:
                from .fixture_dispatch import protected_slots_clear
                from pathlib import Path
                if not protected_slots_clear(snapshot,current,Path(root)/"state"):
                    return None
            try:
                result = publish(kind, snapshot, now, root=root, clock=clock)
            except (ValueError, KeyError, TypeError, RuntimeError, OSError) as exc:
                from .queue_retry import failure_reason
                result = {"status": "held", "reason": failure_reason(exc)}
        # A confirmed slot with no new, sendable evidence never traps the
        # routine queue. A warning always protects its own exact minute.
        if kind == "confirmed" and (result.get("status") not in {"sent", "partial"}
                or (result.get("status") == "partial" and not result.get("new_telegram"))):
            # Repeated rejected/uncertain or Discord-only retries cannot
            # reserve the entire recovery window ahead of other editions.
            return None
        if kind == "confirmed":
            next_at = current + timedelta(minutes=45)
    if not isinstance(result, dict):
        raise ValueError("Invalid price route result")
    return {"status": "price-reserved", "at": now.isoformat(), "eastern_at": now.astimezone(ZONE).isoformat(),
            "queue_enumerated": False, "posts_processed": 0, "new_posts": int(result.get("status") == "sent"),
            "posts_failed": 0, "posts_retry_pending": 0, "price_mode": mode,
            "daily_prices": {k: v for k, v in result.items() if k in {"status", "reason", "identity"}},
            "next_due": {"post": "daily-price-" + kind, "trigger": next_at.astimezone(timezone.utc).isoformat()}}
