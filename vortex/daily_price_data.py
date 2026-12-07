"""Read-only data for two distinct daily editions. No send, render, or schedule."""
from datetime import datetime, timedelta, timezone
from .price_prediction_board import SOURCE, UK, RequiredInput, official_clock, select_rows

MAX_AGE = timedelta(minutes=15)


def _clock(snapshot, now):
    if now.tzinfo is None or snapshot.fetched_at.tzinfo is None:
        raise RequiredInput("Timezone-aware check and fetch times required")
    if not timedelta(0) <= now - snapshot.fetched_at <= MAX_AGE:
        raise RequiredInput("New official snapshot needed")
    deadline, updated = official_clock({"game_config": snapshot.game_config}, now)
    return deadline.astimezone(timezone.utc), updated


def forecast_preview(snapshot, now):
    """Only in the exact target minute; None is not a prediction or a send."""
    update, updated = _clock(snapshot, now)
    target = update - timedelta(hours=1)
    if not target <= now < target + timedelta(minutes=1):
        return None
    try:
        rises, falls = select_rows(snapshot, update)
    except RequiredInput:
        return None
    def pack(rows):
        return [{"id": r["player"]["id"], "name": r["player"]["web_name"],
                 "price_tenths": r["player"]["now_cost"], "likelihood_band": r["likelihood"],
                 "projected_threshold_progress_percent": r["projected"]} for r in rows]
    return {"edition": "daily-price-warning", "source": SOURCE, "update_at": update.isoformat(),
            "target_at": target.isoformat(), "source_updated_at": updated.isoformat(),
            "rises": pack(rises), "falls": pack(falls)}


def observation(snapshot, now, season):
    """Capture a full official roster. Reject partial/malformed identities or stale data."""
    deadline, _ = _clock(snapshot, now)
    rows = {}
    if not season or not snapshot.players:
        raise RequiredInput("Season and full official roster required")
    for p in snapshot.players:
        code, cost, name = p.get("code"), p.get("now_cost"), p.get("web_name")
        if (type(code) is not int or code <= 0 or str(code) in rows or
                type(cost) is not int or cost <= 0 or not isinstance(name, str) or not name.strip()):
            raise RequiredInput("Incomplete or duplicated official player price")
        rows[str(code)] = [cost, name]
    return {"season": season, "at": snapshot.fetched_at.isoformat(),
            "deadline": deadline.isoformat(), "players": rows}


def confirmed_preview(before, after):
    """Caller persists the last pre-update observation and post-update snapshot.

    Accept only a single strictly bracketed deadline, with fresh comparable rosters.
    No projection is used and no exact minute of settlement is claimed.
    Empty/incompatible evidence is not a confirmed-edition result.
    """
    if not before or not after or not before["season"] or before["season"] != after["season"]:
        return None
    at, cutoff, later, next_cutoff = (datetime.fromisoformat(v) for v in
        (before["at"], before["deadline"], after["at"], after["deadline"]))
    if (any(x.tzinfo is None for x in (at, cutoff, later, next_cutoff))
            or not at < cutoff <= later < next_cutoff
            or cutoff-at > timedelta(hours=2) or later-cutoff > timedelta(hours=2)
            or (next_cutoff.astimezone(UK).date()-cutoff.astimezone(UK).date()).days != 1):
        return None
    old, new = before["players"], after["players"]
    if not old or not new:
        return None
    # Official registrations/departures have no comparable pair. Large roster loss
    # indicates a partial snapshot, not a quiet day. Never call new listings rises.
    overlap = old.keys() & new.keys()
    if len(overlap) < 0.95 * max(len(old), len(new)):
        return None
    changes = [{"code": int(code), "name": new[code][1], "from_tenths": old[code][0],
                "to_tenths": new[code][0]} for code in sorted(overlap, key=int)
               if old[code][0] != new[code][0]]
    if not changes:
        return None
    return {"edition": "daily-price-confirmed", "source": SOURCE, "season": after["season"],
            "update_at": cutoff.isoformat(), "last_before": at.isoformat(), "first_after": later.isoformat(),
            "rises": [r for r in changes if r["to_tenths"] > r["from_tenths"]],
            "falls": [r for r in changes if r["to_tenths"] < r["from_tenths"]]}
