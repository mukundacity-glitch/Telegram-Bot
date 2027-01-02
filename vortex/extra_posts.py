"""Three additional FPL VORTEX Telegram editions, preserving all legacy posts.

All gameweek fixtures, scores, badges, FDRs and player statistics originate
from the SAME official FPL snapshot. Optional odds come from a separate,
timestamp-verified bookmaker source, never estimated from FPL difficulty.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from zoneinfo import ZoneInfo

from .fpl import FplSnapshot, upcoming_deadline
from .market_odds import verified_match_odds
from .solio import solio_match_projections
from .recommendations import number, integer, display

ET = ZoneInfo("America/New_York")
POS = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}


@dataclass(frozen=True)
class ExtraPost:
    kind: str
    title: str
    kicker: str
    caption: str
    data_at: str
    gw: int
    footer: str
    fixtures: tuple[dict[str, Any], ...] = ()
    team_analysis: dict[str, Any] | None = None
    transfers: tuple[dict[str, Any], ...] = ()
    start_bench: tuple[dict[str, Any], ...] = ()


def caption(lines: list[str], gw: int) -> str:
    """Four short factual/action lines plus one line of exactly four hashtags."""
    if len(lines) != 4 or any(not line.strip() for line in lines):
        raise ValueError("Task 2 caption requires four lines plus hashtag line")
    body = [s.replace("#", "").replace("\n", " ").strip() for s in lines]
    result = "\n".join([*body, f"#FPL #GW{gw} #FPLVortex #PremierLeague"])
    if len(result) > 280 or len(result.splitlines()) != 5:
        raise ValueError("New caption exceeds original X limits")
    return result


def _next_fixtures(snapshot: FplSnapshot) -> list[dict[str, Any]]:
    gw = snapshot.gameweek()
    if not gw:
        raise ValueError("Cannot determine a confirmed future FPL Gameweek")
    data = [f for f in snapshot.fixtures if f.get("event") == gw
            and not f.get("finished")
            and isinstance(f.get("team_h"), int) and isinstance(f.get("team_a"), int)]
    data.sort(key=lambda f: (f.get("kickoff_time") or "9999", f.get("id") or 0))
    if not data:
        raise ValueError("No confirmed upcoming FPL fixtures")
    if len(data) > 12:
        raise ValueError("More than twelve fixtures; refuse to silently omit matchups")
    return data


def _fixture_name(snapshot: FplSnapshot, item: dict[str, Any], side: str) -> str:
    team = snapshot.teams.get(item.get(f"team_{side}"), {})
    return str(team.get("short_name") or "TBD")


def _fixture_model(snapshot: FplSnapshot, item: dict[str, Any],
                   market: dict[str, Any] | None = None) -> dict[str, Any]:
    home, away = snapshot.teams.get(item["team_h"], {}), snapshot.teams.get(item["team_a"], {})
    odds = market or {}
    return {
        "id": item.get("id"),
        "home": str(home.get("short_name") or "TBD"),
        "away": str(away.get("short_name") or "TBD"),
        "home_name": str(home.get("name") or "TBD"),
        "away_name": str(away.get("name") or "TBD"),
        "home_code": home.get("code"),
        "away_code": away.get("code"),
        "h_fdr": item.get("team_h_difficulty"),
        "a_fdr": item.get("team_a_difficulty"),
        "kickoff": item.get("kickoff_time") or "TBD",
        "home_goals": odds.get("home_goals"),
        "away_goals": odds.get("away_goals"),
        "home_cs": odds.get("home_cs"),
        "away_cs": odds.get("away_cs"),
        "home_win_market_pct": odds.get("home_win_market_pct"),
        "draw_market_pct": odds.get("draw_market_pct"),
        "away_win_market_pct": odds.get("away_win_market_pct"),
        "win_market_bookmakers": odds.get("win_market_bookmakers", 0),
        "bookmakers_home": odds.get("home_books", 0),
        "bookmakers_away": odds.get("away_books", 0),
        "home_quote_utc": odds.get("home_quote_utc"),
        "away_quote_utc": odds.get("away_quote_utc"),
        "odds_source": odds.get("source") or "NO VERIFIED GOAL/CS MODEL",
        "model_generated_utc": odds.get("model_generated_utc"),
    }


def _player_model(snapshot: FplSnapshot, player: dict[str, Any]) -> dict[str, Any]:
    fixture = snapshot.fixtures_for_gameweek(player)
    opp = " · ".join(f"{opp} ({venue}) FDR {fd if fd is not None else 'N/A'}"
                     for opp, venue, fd, _ in fixture) if fixture else "BLANK"
    fdrs = [fd for _, _, fd, _ in fixture]
    average = sum(fdrs) / len(fdrs) if fdrs and all(isinstance(f, int) and f > 0 for f in fdrs) else None
    return {
        "id": player.get("id"), "name": snapshot.name(player),
        "team": snapshot.team(player), "club_code": snapshot.team_code(player),
        "photo_code": snapshot.photo_code(player),
        "position": POS.get(player.get("element_type"), "N/A"),
        "price": snapshot.price(player), "cost": player.get("now_cost"),
        "form": display(player.get("form"), 1),
        "form_value": number(player.get("form")),
        "minutes": player.get("minutes"),
        "ppg": number(player.get("points_per_game")),
        "ownership": display(player.get("selected_by_percent"), 1),
        "status": str(player.get("status") or "u"),
        "chance": player.get("chance_of_playing_next_round"),
        "opponent": opp, "fdr": average,
        "matches": tuple(fixture),
        "in_event": player.get("transfers_in_event"),
        "out_event": player.get("transfers_out_event"),
    }


def _score(player: dict[str, Any]) -> float:
    form = player.get("form_value")
    mins = integer(player.get("minutes"))
    fd = player.get("fdr")
    if form is None or mins is None:
        return -100
    health = 1.0 if player.get("status") == "a" else -7
    if isinstance(player.get("chance"), int) and player["chance"] < 75:
        health -= 5
    fixture = (4 - fd) * 0.9 if fd is not None else -6
    return form + min(1.6, mins / 1500) + fixture + health


def _team_history(snapshot: FplSnapshot, team_id: int, limit: int = 9) -> list[dict[str, Any]]:
    rows = []
    for f in snapshot.fixtures:
        if f.get("finished") is not True or team_id not in (f.get("team_h"), f.get("team_a")):
            continue
        sh, sa = integer(f.get("team_h_score")), integer(f.get("team_a_score"))
        if sh is None or sa is None:
            continue
        home = f.get("team_h") == team_id
        other = f.get("team_a") if home else f.get("team_h")
        rows.append({
            "kickoff": f.get("kickoff_time") or "",
            "gw": f.get("event"),
            "opponent": snapshot.teams.get(other, {}).get("short_name", "TBD"),
            "venue": "H" if home else "A",
            "gf": sh if home else sa, "ga": sa if home else sh,
        })
    rows.sort(key=lambda r: r["kickoff"])
    return rows[-limit:]


def _best_team(snapshot: FplSnapshot, upcoming: list[dict[str, Any]],
               current: datetime, excluded_ids=frozenset()) -> dict[str, Any]:
    candidates = []
    for f in upcoming:
        for side in ("h", "a"):
            fid = f.get(f"team_{side}")
            fd = f.get(f"team_{side}_difficulty")
            if not isinstance(fd, int) or not 1 <= fd <= 5:
                continue
            club = snapshot.teams.get(fid, {})
            if not club:
                continue
            candidates.append((fd, str(club.get("short_name") or ""), fid, f, side))
    candidates.sort(key=lambda r: (r[0], r[1]))
    attractive = [c for c in candidates if c[0] <= 3] or candidates
    if not attractive:
        raise ValueError("Unable to select a fixture-based team")
    # Rotate the focal club daily among the most favourable options; maintain
    # verified selection criteria while avoiding identical daily editions.
    pool = attractive[:min(8, len(attractive))]
    start = current.astimezone(ET).date().toordinal() % len(pool)
    # Choose only from distinct, current, eligible official player IDs.
    # Ownership, not a synthetic form score, orders the featured options.
    for fdr, _, team_id, fixture, side in pool[start:] + pool[:start]:
        available = {}
        for player in snapshot.players:
            pid = player.get("id")
            ownership = number(player.get("selected_by_percent"))
            if (type(pid) is not int or pid in excluded_ids or player.get("team") != team_id
                    or player.get("status") != "a" or not snapshot.photo_code(player)
                    or not snapshot.team_code(player) or ownership is None or not 0 <= ownership <= 100
                    or type(player.get("now_cost")) is not int or player["now_cost"] <= 0):
                continue
            row = _player_model(snapshot, player)
            if row["form_value"] is None or row["minutes"] is None or row["fdr"] is None:
                continue
            available[pid] = (ownership, row)
        featured = [row for _, row in sorted(available.values(),
                    key=lambda item: (-item[0], item[1]["id"]))[:3]]
        if len(featured) == 3 and _team_history(snapshot, team_id):
            break
    else:
        raise ValueError("Not enough distinct verified same-club players for team analysis")
    opp_id = fixture["team_a" if side == "h" else "team_h"]
    club = snapshot.teams[team_id]
    goals = _team_history(snapshot, team_id)
    return {
        "team_id": team_id, "team": str(club.get("name")), "short": str(club.get("short_name")),
        "code": club.get("code"),
        "opponent": snapshot.teams.get(opp_id, {}).get("short_name", "TBD"),
        "opponent_code": snapshot.teams.get(opp_id, {}).get("code"),
        "venue": "H" if side == "h" else "A", "fdr": fdr,
        "history": goals, "players": featured, "selection_metric": "selected_by_percent",
        "gf_total": sum(x["gf"] for x in goals) if goals else None,
        "ga_total": sum(x["ga"] for x in goals) if goals else None,
        "period": f"LAST {len(goals)} COMPLETED MATCHES",
        "action": "TARGET / MONITOR" if fdr <= 3 else "HOLD / MONITOR",
    }


def _transfers(snapshot: FplSnapshot) -> list[dict[str, Any]]:
    # A comparison in every position, not a rewrite of the existing 2 PM post.
    players = [_player_model(snapshot, p) for p in snapshot.players
               if isinstance(p.get("now_cost"), int)
               and p.get("element_type") in POS]
    rows: list[dict[str, Any]] = []
    for position in POS.values():
        outgoing = [p for p in players if p["position"] == position
                    and integer(p["out_event"]) is not None
                    and isinstance(p.get("photo_code"), int) and isinstance(p.get("club_code"), int)]
        outgoing.sort(key=lambda p: (-p["out_event"], str(p["name"])))
        incoming = [p for p in players if p["position"] == position
                    and integer(p["in_event"]) is not None and p["status"] == "a"
                    and p["fdr"] is not None and _score(p) > -20
                    and isinstance(p.get("photo_code"), int)]
        incoming.sort(key=lambda p: (-_score(p), -p["in_event"]))
        if not outgoing:
            raise ValueError(f"No verified transfer-out record for {position}")
        # Consider high transfers-out but do not force a swap when not supported.
        best_row = None
        for out in outgoing[:30]:
            options = [p for p in incoming if p["id"] != out["id"]
                       and p["team"] != out["team"]
                       and p["cost"] <= out["cost"] + 5
                       and p["cost"] >= out["cost"] - 35]
            option = options[0] if options else None
            delta = (_score(option) - _score(out)) if option else None
            should_swap = bool(option and delta is not None and delta >= 2.0
                               and (out["status"] != "a" or out["fdr"] is None
                                    or out["form_value"] is None
                                    or option["fdr"] <= out["fdr"]))
            reason = (
                f"Official availability risk; alternative has next-GW FDR {display(option['fdr'],1)}."
                if should_swap and out["status"] != "a"
                else f"Better fixture/form indicators; next-GW FDR {display(option['fdr'],1)}."
                if should_swap else
                "Popularity alone does not justify a move; HOLD and review minutes."
            )
            candidate = {"position": position, "out": out, "incoming": option if should_swap else None,
                         "verdict": "SELL → BUY" if should_swap else "HOLD",
                         "reason": reason, "period": "FPL EVENT-TO-DATE"}
            if best_row is None or should_swap:
                best_row = candidate
            if should_swap:
                break
        if best_row is None:
            raise ValueError(f"Unable to choose transfer comparison for {position}")
        rows.append(best_row)
    return rows


def most_transferred_in(snapshot, excluded_ids=frozenset()):
    """Highest verified event inflow per position, excluding already featured IDs."""
    unique = {}
    for p in snapshot.players:
        pid, count = p.get("id"), p.get("transfers_in_event")
        if (type(pid) is not int or pid in excluded_ids or type(count) is not int or count <= 0
                or p.get("element_type") not in POS or not snapshot.team_code(p)
                or not snapshot.photo_code(p) or type(p.get("now_cost")) is not int
                or p["now_cost"] <= 0):
            continue
        if pid in unique:
            raise ValueError("Duplicate official player identity")
        unique[pid] = p
    rows = []
    for position, label in POS.items():
        ranked = sorted((p for p in unique.values() if p["element_type"] == position),
                        key=lambda p: (-p["transfers_in_event"], p["id"]))
        if not ranked:
            raise ValueError(f"No distinct verified transfer-in candidate for {label}")
        rows.append({"position": label, "player": _player_model(snapshot, ranked[0]),
                     "metric": "transfers_in_event"})
    return tuple(rows)


def generate_extra(kind: str, snapshot: FplSnapshot, now: datetime, *, excluded_ids=frozenset()) -> ExtraPost:
    if kind == "start_bench":
        from .decision_board import start_bench
        return start_bench(snapshot, now)
    if kind not in {"projections", "team_analysis", "transfer_suggestions", "most_transferred_in"}:
        raise ValueError("Unsupported extra post kind")
    gw = snapshot.gameweek()
    deadline = upcoming_deadline(snapshot)
    if not gw or deadline is None:
        raise ValueError("No verified next-GW deadline for new post")
    time_label = snapshot.fetched_at.astimezone(ET).strftime("%d %b %Y · %I:%M %p ET")
    if kind == "projections":
        future = _next_fixtures(snapshot)
        odds = verified_match_odds(snapshot, future)
        # An independent two-bookmaker market takes priority; otherwise use
        # fresh public Solio model values, never FDR masquerading as prG/CS%.
        complete = lambda m: bool(m and all(m.get(k) is not None for k in (
            "home_goals", "away_goals", "home_cs", "away_cs")))
        missing = [f for f in future if not complete(odds.get(f.get("id")))]
        solio = solio_match_projections(snapshot, future) if missing else {}
        chosen = {f["id"]: (odds.get(f["id"]) if complete(odds.get(f["id"]))
                             else solio.get(f["id"]) or odds.get(f["id"]))
                  for f in future}
        from .odds_recovery import recover
        uncovered = [f for f in future if not complete(chosen.get(f["id"]))]
        if uncovered:
            chosen.update({fid: value for fid, value in recover(snapshot, uncovered).items() if complete(value)})
        games = tuple(_fixture_model(snapshot, f, chosen.get(f.get("id"))) for f in future)
        n = len(games)
        confirmed = sum(1 for f in games if complete(chosen.get(f["id"])))
        solio_count = sum(1 for f in games if "Solio Analytics" in f["odds_source"])
        extra_sources = any((chosen.get(f["id"]) or {}).get("forecast_source") in ("W","F") for f in future)
        label = ("market / Solio / public odds / FPL results model" if extra_sources else
                 "Solio Analytics market-informed model" if solio_count == confirmed and confirmed
                 else "verified markets + Solio model" if solio_count
                 else "verified independent bookmaker markets" if confirmed
                 else "no fresh verified goal/CS data")
        c = caption([
            f"GW{gw}: {n} verified matchups for the next GW.",
            f"{confirmed}/{n} have source-verified projected goals and CS odds.",
            f"Source: {label}; FDR is not a goal forecast.",
            "MONITOR fixtures and team news before investing.",
        ], gw)
        return ExtraPost(kind, f"GW{gw} · GOALS & CLEAN SHEETS", "ALL CLUBS · 10 MATCHUPS WHEN STANDARD",
                         c, time_label, gw, "Official FPL · " + label, fixtures=games)
    if kind == "most_transferred_in":
        rows = most_transferred_in(snapshot, excluded_ids)
        c = caption([
            f"GW{gw}: Most transferred-in distinct picks by position.",
            "Ranked by official FPL event-to-date transfer inflow.",
            "GK, DEF, MID and FWD; ownership is not the ranking metric.",
            "MONITOR minutes and team news before transferring.",
        ], gw)
        return ExtraPost(kind, f"GW{gw} · MOST TRANSFERRED-IN",
                         "GK · DEF · MID · FWD", c, time_label, gw,
                         "Official FPL event-to-date transfers", transfers=rows)
    if kind == "team_analysis":
        subject = _best_team(snapshot, _next_fixtures(snapshot), now, excluded_ids)
        c = caption([
            f"GW{gw}: {subject['short']} attack and defence evaluated.",
            f"Next: {subject['opponent']} ({subject['venue']}), official FDR {subject['fdr']}.",
            f"Verified GF/GA: {subject['period'].lower()}.",
            "START/HOLD only after checking minutes and team availability.",
        ], gw)
        return ExtraPost(kind, f"GW{gw} · TEAM DECISION DESK", "ATTACK · DEFENCE · FPL OPTIONS",
                         c, time_label, gw, "Official FPL fixture scores and player totals",
                         team_analysis=subject)
    rows = tuple(_transfers(snapshot))
    swaps = sum(row["verdict"] != "HOLD" for row in rows)
    c = caption([
        f"GW{gw}: transfer calls across GK, DEF, MID and FWD.",
        f"{swaps} qualified swaps; {4-swaps} HOLD alternatives.",
        "Official event transfers; budget and fixture-aware options.",
        "HOLD unless a better value improves your own team.",
    ], gw)
    return ExtraPost(kind, f"GW{gw} · TRANSFER SUGGESTIONS", "GK · DEF · MID · FWD · BUY / HOLD / SELL",
                     c, time_label, gw, "Official Fantasy Premier League API",
                     transfers=rows)
