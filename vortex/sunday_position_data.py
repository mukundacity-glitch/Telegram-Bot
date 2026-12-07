"""Sunday Position Watch: next-deadline picks from live official FPL only."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import escape
from math import isfinite
from typing import Any

import requests

from .editorial_inputs import RequiredInput
from .fpl import FplSnapshot, score, upcoming_deadline
from .recommendations import completed_rounds, get_history

TITLE = "SUNDAY POSITION WATCH"
_SECTIONS = (
    (3, "MID", "Midfielders", 4, "expected_goal_involvements", "L3 xGI"),
    (2, "DEF", "Defenders", 4, "clean_sheets", "L3 CS"),
    (1, "GK", "Goalkeepers", 2, "saves", "L3 saves"),
    (4, "FWD", "Forwards", 3, "expected_goal_involvements", "L3 xGI"),
)
_MIN_SEASON_MINUTES = 450
_MIN_RECENT_MINUTES = 70
_MAX_SNAPSHOT_AGE = timedelta(minutes=30)
_MAX_SNAPSHOT_CLOCK_SKEW = timedelta(minutes=5)
HistoryLoader = Callable[[int, requests.Session], list[dict[str, Any]]]


@dataclass(frozen=True)
class PositionFixture:
    opponent: str
    venue: str
    fdr: int
    opponent_code: int | None
    fixture_id: int
    kickoff: datetime


@dataclass(frozen=True)
class PositionPick:
    player_id: int
    name: str
    team: str
    team_code: int | None
    photo_code: int | None
    price: str
    ownership: float
    form: float
    recent_minutes: tuple[int, int, int]
    recent_points: int
    metric_label: str
    metric_value: float | int
    fixtures: tuple[PositionFixture, ...]


@dataclass(frozen=True)
class PositionSection:
    position: str
    title: str
    players: tuple[PositionPick, ...]


@dataclass(frozen=True)
class PositionWatch:
    gw: int
    data_at: datetime
    through_gw: int
    sections: tuple[PositionSection, ...]
    caption: str

    @property
    def title(self) -> str:
        return TITLE


def _number(value: Any, *, minimum: float = 0) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return parsed if isfinite(parsed) and parsed >= minimum else None


def _stamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.utcoffset() is not None else None


def _scheduled_fixtures(
    snapshot: FplSnapshot, gw: int, now: datetime,
) -> dict[int, tuple[PositionFixture, ...]]:
    by_club: dict[int, list[PositionFixture]] = {}
    incomplete: set[int] = set()
    seen: set[int] = set()
    for row in snapshot.fixtures:
        if row.get("event") != gw:
            continue
        fixture_id = row.get("id")
        home, away = row.get("team_h"), row.get("team_a")
        if (type(fixture_id) is not int or fixture_id in seen or home == away
                or type(home) is not int or home not in snapshot.teams
                or type(away) is not int or away not in snapshot.teams):
            raise RequiredInput(f"GW{gw} official fixture identifiers are incomplete")
        seen.add(fixture_id)
        kickoff = _stamp(row.get("kickoff_time"))
        for club, rival, venue, key in ((home, away, "H", "team_h_difficulty"),
                                       (away, home, "A", "team_a_difficulty")):
            team = snapshot.teams[rival]
            short_name = team.get("short_name")
            difficulty = row.get(key)
            if (kickoff is None or kickoff <= now or row.get("started") is True
                    or row.get("finished") is not False or not short_name
                    or type(difficulty) is not int or not 1 <= difficulty <= 5):
                # Never show just half of a double if its other fixture is unverified.
                incomplete.add(club)
                continue
            code = team.get("code")
            by_club.setdefault(club, []).append(PositionFixture(
                str(short_name), venue, difficulty, code if type(code) is int else None,
                fixture_id, kickoff,
            ))
    return {
        club: tuple(sorted(matches, key=lambda game: (game.kickoff, game.fixture_id)))
        for club, matches in by_club.items() if club not in incomplete
    }


def _recent(
    rows: list[dict[str, Any]], fixtures: dict[int, dict[str, Any]], through: int,
) -> list[dict[str, Any]]:
    verified: dict[int, tuple[datetime, dict[str, Any]]] = {}
    seen: set[int] = set()
    for row in rows:
        key = row.get("fixture")
        fixture = fixtures.get(key) if type(key) is int else None
        if not fixture:
            continue
        when = _stamp(fixture.get("kickoff_time"))
        was_home = row.get("was_home")
        if (key in seen or row.get("round") != fixture["event"] or when is None
                or type(was_home) is not bool
                or row.get("opponent_team") != fixture["team_a" if was_home else "team_h"]):
            return []
        seen.add(key)
        verified[key] = (when, row)
    matches = [row for _, row in sorted(verified.values(), key=lambda item: (
        item[0], item[1]["fixture"]))][-3:]
    return matches if len(matches) == 3 and any(row["round"] == through for row in matches) else []


def _caption(gw: int, through: int, sections: tuple[PositionSection, ...]) -> str:
    from .graphic_numbers import updated_label
    header = f'{updated_label("form-minutes-targets")} • ⚽ GW{gw} | {TITLE}'
    body = [
        f"{section.position}: {', '.join(escape(p.name, quote=False) for p in section.players)}"
        for section in sections
    ]
    footer = (
        f"Official FPL form, price and ownership; latest 3 completed matches through GW{through}. "
        f"Opponent, venue and FDR are for GW{gw} only. Watchlist, not a starting-XI prediction."
        f"\n#FPL #GW{gw} #FPLVORTEX"
    )
    caption = "\n".join((header, *body, footer))
    if len(caption.encode("utf-16-le")) // 2 > 950:
        # Telegram limits photo captions; keep the full names on the graphic.
        return "\n".join((header, "4 midfielders · 4 defenders · 2 keepers · 3 forwards", footer))
    return caption


def build_sunday_position_watch(
    snapshot: FplSnapshot,
    now: datetime,
    *,
    session: requests.Session | None = None,
    history_loader: HistoryLoader | None = None,
    media_eligible: Callable[[int | None, int | None], bool] | None = None,
) -> PositionWatch:
    """Rank verified players with the previous watches' points/xGI/FDR heuristic.

    The score is only an editorial ordering: never exposed as expected points.
    Recent figures exclude the live GW and are joined to finished official matches.
    Hold the post if any position lacks enough eligible players.
    """
    if now.utcoffset() is None or snapshot.fetched_at.utcoffset() is None:
        raise RequiredInput("Position Watch requires timezone-aware sources")
    if not -_MAX_SNAPSHOT_CLOCK_SKEW <= now - snapshot.fetched_at <= _MAX_SNAPSHOT_AGE:
        raise RequiredInput("Position Watch official snapshot must be freshly fetched")
    now = max(now, snapshot.fetched_at)
    deadline = upcoming_deadline(snapshot)
    gw = snapshot.gameweek()
    if not gw or deadline is None or deadline <= now:
        raise RequiredInput("Position Watch requires a verified future FPL deadline")
    rounds = [n for n in completed_rounds(snapshot, limit=3) if n < gw]
    if len(rounds) != 3:
        raise RequiredInput("Position Watch requires at least three completed official gameweeks")
    through = max(rounds)
    historical_fixtures = {
        row["id"]: row for row in snapshot.fixtures if row.get("event") in rounds
        and row.get("finished") is True and type(row.get("id")) is int
    }
    schedules = _scheduled_fixtures(snapshot, gw, now)
    loader = history_loader or get_history
    sections: list[PositionSection] = []
    used: set[int] = set()
    with requests.Session() as local_session:
        for pos, short, title, count, metric, label in _SECTIONS:
            pool = [
                player for player in snapshot.players
                if (player.get("status") == "a" and player.get("element_type") == pos
                    and type(player.get("id")) is int and player["id"] > 0
                    and type(player.get("team")) is int and player["team"] in schedules
                    and type(player.get("minutes")) is int and player["minutes"] >= _MIN_SEASON_MINUTES
                    and type(player.get("now_cost")) is int and player["now_cost"] > 0
                    and snapshot.name(player) != "Unknown"
                    and all(_number(player.get(k)) is not None for k in ("form", "points_per_game", "ep_next"))
                    and (0 <= (_number(player.get("selected_by_percent")) or 0) <= 100)
                    and _number(player.get("selected_by_percent")) is not None)
            ]
            pool.sort(key=lambda player: (-score(player), snapshot.name(player).casefold(), player["id"]))
            selected: list[tuple[float, PositionPick]] = []
            visited: set[int] = set()
            for player in pool[:45]:
                player_id = player["id"]
                if player_id in used or player_id in visited:
                    continue
                visited.add(player_id)
                rows = _recent(loader(player_id, session or local_session), historical_fixtures, through)
                if not rows:
                    continue
                mins = tuple(row.get("minutes") for row in rows)
                pts = [row.get("total_points") for row in rows]
                xgi = [_number(row.get("expected_goal_involvements")) for row in rows]
                values = [_number(row.get(metric)) for row in rows]
                if (not all(type(m) is int and _MIN_RECENT_MINUTES <= m <= 90 for m in mins)
                        or not all(type(p) is int for p in pts)
                        or any(v is None for v in (*xgi, *values))
                        or (pos in (1, 2) and not all(value.is_integer() for value in values))):
                    continue
                club_code = snapshot.team_code(player)
                photo_code = snapshot.photo_code(player)
                matches = schedules[player["team"]]
                total = sum(values)
                rank = ((sum(pts) + 2 * sum(xgi)) * 90 / sum(mins)
                        + 3 - sum(match.fdr for match in matches) / len(matches))
                selected.append((rank, PositionPick(
                    player_id, " ".join(snapshot.name(player).split()), snapshot.team(player),
                    club_code, photo_code, snapshot.price(player),
                    float(player["selected_by_percent"]), float(player["form"]), mins, sum(pts),
                    label, int(total) if pos in (1, 2) else round(total, 2), matches,
                )))
                if len(selected) >= max(2 * count, count + 4):
                    break
            selected.sort(key=lambda item: (-item[0], -item[1].form, item[1].name.casefold(),
                                            item[1].player_id))
            picks = []
            for _, pick in selected:
                if media_eligible is not None and not media_eligible(pick.photo_code, pick.team_code):
                    continue
                picks.append(pick)
                if len(picks) == count:
                    break
            picks = tuple(picks)
            if len(picks) != count:
                raise RequiredInput(f"GW{gw} Position Watch needs {count} verified {title.lower()}; found {len(picks)}")
            used.update(pick.player_id for pick in picks)
            sections.append(PositionSection(short, title, picks))
    grouped = tuple(sections)
    return PositionWatch(gw, snapshot.fetched_at.astimezone(timezone.utc), through,
                         grouped, _caption(gw, through, grouped))
