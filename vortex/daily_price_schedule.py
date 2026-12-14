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
# Keep the scheduled time unchanged and match the live fixture planner's 07:00–10:00 ET lane.
# The warning's exact minute and all transport guards remain independent.
CONFIRMED_WINDOW = timedelta(hours=3)


def enabled():
    return os.getenv("FPL_NEW_DAILY_PRICES_ENABLED", "").lower() == "true"


def phase(snapshot, now):
    """Return a preparation/reservation/publication opportunity, or None."""
    local = now.astimezone(ZONE)
    from .fixture_dispatch import live_enabled
    morning = local.replace(hour=7 if live_enabled(now) else 5, minute=0, second=0, microsecond=0)
    if morning-timedelta(minutes=10) <= local < morning:
        return "confirmed-prepare", morning
    if morning <= local < morning+CONFIRMED_WINDOW:
        return "confirmed", morning
    try:
        deadline, _ = _clock(snapshot, now)
    except (RequiredInput, AttributeError, TypeError):
        return None
    target = deadline - WARNING_LEAD
    if target-RESERVE <= now < target-PREPARE_LEAD:
        return "reserve", target-PREPARE_LEAD
    if target-PREPARE_LEAD <= now < target:
        return "warning-prepare", target
    if target <= now < target+WARNING_WINDOW:
        return "warning", target+WARNING_WINDOW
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
            try:
                result = publish(kind, snapshot, now, root=root, clock=clock)
            except (ValueError, KeyError, TypeError, RuntimeError, OSError) as exc:
                from .queue_retry import failure_reason
                result = {"status": "held", "reason": failure_reason(exc)}
        # A confirmed slot with no new, sendable evidence never traps the
        # routine queue. A warning always protects its own exact minute.
        if kind == "confirmed" and result.get("status") not in {"sent", "partial"}:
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
