"""Collect official evidence for the forthcoming price graphics. Never publish."""
from datetime import datetime, timedelta, timezone

from .autonomous_schedule import season_id
from .daily_price_data import HISTORY_DAYS, _clock, confirmed_preview, forecast_preview, observation
from .price_prediction_board import RequiredInput
from .syndication import load_journal, save_journal

PRE_DEADLINE = timedelta(minutes=55)
POST_MIN = timedelta(minutes=15)
POST_LIMIT = timedelta(hours=2)


def _parse(stamp):
    return datetime.fromisoformat(stamp).astimezone(timezone.utc)


def observe(snapshot, now, journal):
    """Keep the last verified pre-cutoff and refresh matches until after settlement."""
    if not getattr(snapshot, "game_config", None) or not getattr(snapshot, "players", None):
        return
    try:
        deadline, _ = _clock(snapshot, now)
    except RequiredInput:
        return
    stamp = snapshot.fetched_at.astimezone(timezone.utc)
    # Only read the journal around the cutoff or at the exact forecast minute.
    warn = deadline-timedelta(hours=1)
    if not (warn <= stamp <= deadline or stamp <= deadline - timedelta(hours=21)):
        return
    state = load_journal(journal)
    old = dict(state)
    if warn <= now < warn + timedelta(minutes=1):
        forecast = forecast_preview(snapshot, now)
        if forecast:
            state["forecast_preview"] = forecast
    if deadline - PRE_DEADLINE <= stamp < deadline:
        try:
            captured = observation(snapshot, now, season_id(snapshot, now))
        except RequiredInput:
            return
        prior = state.get("before")
        if not prior or _parse(prior["at"]) < stamp:
            state["before"] = captured
    else:
        prior = state.get("before")
        if prior and POST_MIN <= stamp - _parse(prior["deadline"]) <= POST_LIMIT:
            checked = state.get("confirmed_preview")
            if not checked or _parse(checked["first_after"]) < stamp:
                try:
                    captured = observation(snapshot, now, season_id(snapshot, now))
                    result = confirmed_preview(prior, captured)
                except (RequiredInput, KeyError, TypeError, ValueError):
                    result = None
                if result:
                    history = dict(state.get("confirmed_history", {}))
                    for item in (checked, result):
                        if item and item.get("update_at"):
                            history[item["update_at"]] = item
                    state["confirmed_history"] = {key: value for key, value in history.items()
                        if timedelta(0) <= stamp - _parse(key) <= timedelta(days=HISTORY_DAYS+1)}
                    state["confirmed_preview"] = result
    if state != old:
        save_journal(journal, state)
