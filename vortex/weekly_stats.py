"""Ten fresh, sourced stories for the permanent Sunday stats board."""
from __future__ import annotations

from collections.abc import Set
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import isfinite

from .content import Card, Content
from .fpl import FPL_BASE, FplSnapshot
from .schedule import TIMEZONE

TITLE = "10 FPL STATS OF THE WEEK"
MAX_AGE = timedelta(days=8)
MIN_NEW_PLAYERS = 7


@dataclass(frozen=True)
class Metric:
    family: str
    key: str
    label: str
    minimum: float
    eligible_positions: tuple[int, ...] = (1, 2, 3, 4)
    decimal: bool = False


METRICS = (
    Metric("Attack", "goals_scored", "Goals scored", 1, (2, 3, 4)),
    Metric("Attack", "assists", "FPL assists", 1, (2, 3, 4)),
    Metric("Attack", "expected_goals", "Expected goals", .45, (2, 3, 4), True),
    Metric("Attack", "expected_assists", "Expected assists", .30, (2, 3, 4), True),
    Metric("Defence", "clean_sheets", "Clean sheets", 1, (1, 2)),
    Metric("Defence", "saves", "Saves", 2, (1,)),
    Metric("Defence", "defensive_contribution", "Defensive contributions", 7, (2, 3, 4)),
    Metric("FPL returns", "total_points", "FPL points", 5),
    Metric("FPL returns", "bonus", "Bonus points", 2),
    Metric("FPL returns", "points_differential", "Differential returns", 4),
)


def _timestamp(raw: str) -> datetime:
    stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("Unzoned official timestamp")
    return stamp


def recent_settled_round(snapshot: FplSnapshot, now: datetime) -> tuple[int, list[dict]]:
    """Require an official points lock, nonempty final fixtures, and recent play."""
    for event in sorted(snapshot.events, key=lambda item: item.get("id") or 0, reverse=True):
        gw = event.get("id")
        if type(gw) is not int or not 1 <= gw <= 38:
            continue
        if event.get("finished") is not True or event.get("data_checked") is not True:
            continue
        fixtures = [row for row in snapshot.fixtures if row.get("event") == gw]
        if not fixtures or any(row.get("finished") is not True for row in fixtures):
            continue
        try:
            kickoffs = [_timestamp(row["kickoff_time"]) for row in fixtures]
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if now - MAX_AGE <= max(kickoffs) <= now:
            return gw, fixtures
    raise ValueError("No recent, officially settled match data; hold this week's stats")


def fetch_round(gw: int, session=None) -> dict:
    import requests
    client = session or requests
    reply = client.get(f"{FPL_BASE}/event/{gw}/live/", timeout=(8, 20))
    reply.raise_for_status()
    payload = reply.json()
    if not isinstance(payload, dict):
        raise ValueError("Invalid official round stats response")
    return payload


def _metric_value(raw, *, decimal: bool = False) -> float | None:
    if type(raw) not in (str, float, int) or (not decimal and type(raw) is not int):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if isfinite(value) and value >= 0 else None


def _season(last_kickoff: datetime) -> str:
    start = last_kickoff.year - (last_kickoff.month < 7)
    return f"{start}-{(start + 1) % 100:02d}"


def _valid_stats(snapshot, fixtures, source):
    ids = {fixture["id"]: {fixture["team_h"], fixture["team_a"]} for fixture in fixtures
           if type(fixture.get("id")) is int and {"team_h", "team_a"} <= fixture.keys()}
    if len(ids) != len(fixtures):
        raise ValueError("Ambiguous official fixture identities in the settled round")
    rows = source.get("elements")
    if not isinstance(rows, list) or len(rows) < 100:
        raise ValueError("Official round stats coverage incomplete")
    stats = {}
    for row in rows:
        if not isinstance(row, dict) or type(row.get("id")) is not int or row["id"] in stats:
            raise ValueError("Missing or duplicate official round player identity")
        if not isinstance(row.get("stats"), dict) or not isinstance(row.get("explain"), list):
            raise ValueError("Official player evidence is incomplete")
        scopes = [item.get("fixture") for item in row["explain"] if isinstance(item, dict)]
        if any(type(fixture_id) is not int or fixture_id not in ids for fixture_id in scopes):
            raise ValueError("Round stats include unverified fixtures")
        stats[row["id"]] = (row["stats"], set(scopes))
    candidates = []
    seen = set()
    for player in snapshot.players:
        code = snapshot.photo_code(player)
        official = stats.get(player.get("id"))
        if not code or not official or not player.get("web_name") or not snapshot.team_code(player):
            continue
        numbers, played_fixtures = official
        minutes = _metric_value(numbers.get("minutes"))
        if not minutes or not played_fixtures or not any(player.get("team") in ids[i] for i in played_fixtures):
            continue
        if code in seen:
            raise ValueError("Duplicate official player image identity")
        seen.add(code)
        candidates.append((code, player, numbers))
    return candidates


def _select(lists, previous_codes):
    # Optimal distinct assignment across ten metric slots. The bitmask tracks
    # filled metrics; the second key enforces the previous-week overlap cap.
    by_player = {}
    for i, candidates in enumerate(lists):
        for rank, candidate in enumerate(candidates):
            by_player.setdefault(candidate[0], []).append((i, rank, candidate))
    full = (1 << len(METRICS)) - 1
    states = {(0, 0): (0, ())}
    for code, options in sorted(by_player.items()):
        future = states.copy()
        for (mask, repeats), (cost, picks) in states.items():
            for i, rank, row in options:
                key = (mask | (1 << i), repeats + (code in previous_codes))
                if mask & (1 << i) or key[1] > len(METRICS) - MIN_NEW_PLAYERS:
                    continue
                value = (cost + rank, picks + ((i, row),))
                if key not in future or value[0] < future[key][0]:
                    future[key] = value
        states = future
    possible = [(value[0], repeats, value[1]) for (mask, repeats), value in states.items() if mask == full]
    if not possible:
        raise ValueError("Fewer than ten materially new, verified stats across all three families")
    return [row for _, row in sorted(min(possible, key=lambda value: value[:2])[2])]


def build(snapshot: FplSnapshot, now: datetime, source_gw: int, source: dict,
          history: list[dict], *, excluded_media: Set[tuple[int, int]] = frozenset()) -> tuple[Content, dict]:
    """Select ten qualified distinct facts and return durable evidence metadata."""
    gw, fixtures = recent_settled_round(snapshot, now)
    if source_gw != gw:
        raise ValueError("Stats payload does not match the latest eligible official round")
    season = _season(max(_timestamp(row["kickoff_time"]) for row in fixtures))
    recent = [item for item in history if item["season"] == season][:4]
    if any(item["source_gw"] == gw for item in recent):
        raise ValueError("This settled gameweek was already covered; no stale repeat")
    previous_codes = {fact["code"] for fact in recent[0]["facts"]} if recent else set()
    previously_reported = {(fact["code"], fact["metric"]) for item in recent for fact in item["facts"]}
    players = _valid_stats(snapshot, fixtures, source)
    lists = []
    for metric in METRICS:
        eligible = []
        for code, player, numbers in players:
            if (code, metric.key) in previously_reported or player.get("element_type") not in metric.eligible_positions:
                continue
            value = _metric_value(numbers.get("total_points" if metric.key == "points_differential" else metric.key),
                                  decimal=metric.decimal)
            if value is None or value < metric.minimum:
                continue
            ownership = None
            if metric.key == "points_differential":
                ownership = _metric_value(player.get("selected_by_percent"), decimal=True)
                if ownership is None or ownership >= 10:
                    continue
            eligible.append((code, player, value, ownership))
        # Only recommend actual top-slice numbers, never pool-filling low values.
        shortlist = sorted(eligible, key=lambda item: (-item[2], item[0]))[:18]
        lists.append([row for row in shortlist
                      if (row[0], snapshot.team_code(row[1])) not in excluded_media])
    selected = _select(lists, previous_codes)
    cards, facts = [], []
    for metric, (code, player, value, ownership) in zip(METRICS, selected, strict=True):
        display = f"{value:.2f}" if metric.decimal else f"{value:.0f}"
        details = f"GW{gw} final" if ownership is None else f"{ownership:.1f}% owned now"
        cards.append(Card(snapshot.name(player), snapshot.team(player), metric.label,
                          (display, details), code, snapshot.team_code(player), {"family": metric.family}))
        facts.append({"code": code, "metric": metric.key, "family": metric.family, "value": value})
    date = now.astimezone(TIMEZONE).date()
    from .graphic_numbers import updated_label
    caption = "\n".join([
        f'{updated_label("daily_stats")} • 10 FPL STATS OF THE WEEK 📊 | {date:%d %b}',
        f"Ten different players, from officially settled GW{gw}.",
        *(f"{card.metrics['family']}: {card.headline} · {card.fields[0]} {card.label.lower()}"
          for card in (cards[0], cards[4], cards[7])),
        "Which number changes your next decision?",
        f"#FPL #FantasyPremierLeague #GW{gw} #FPLVORTEX",
    ])
    link = f"{FPL_BASE}/event/{gw}/live/"
    article = Content("daily_stats", TITLE, f"GW{gw} FINAL • {date:%d %b %Y}", tuple(cards),
                      "", caption, snapshot.fetched_at.astimezone(timezone.utc).isoformat(), gw, "Official FPL")
    return article, {"source_gw": gw, "season": season, "facts": facts, "source_url": link}
