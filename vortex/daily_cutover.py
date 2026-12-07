"""Slots 2 and 4: one serialized GitHub check and one daily publication opportunity.

No new cron or publisher; permanent public IDs come from graphic_numbers.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json

from .autonomous_schedule import ET, Slot, season_id, slot_start
from .research_gap import verified_gap

KINDS = {"most-transferred-in": "most_transferred_in", "team-decision-desk": "team_analysis"}
RESEARCH_STATE = "_daily_cutover_research"


def slots(now):
    # 05:30 is the first approved time in the requested five-o'clock hour.
    # Saturday has a 22:30 edition. Use the vacant 15:30 slot;
    # preserve 10:30 as an open daily recovery/price opportunity.
    desk = (15, 30) if now.astimezone(ET).weekday() == 5 else (22, 0)
    return (Slot("task2", "most-transferred-in", 5, 30),
            Slot("task2", "team-decision-desk", *desk))


def day_key(slot, now):
    return f"{now.astimezone(ET).date()}:cutover:{slot.edition}"


def research_window(slot, now):
    t = now.astimezone(ET)
    hm = (t.hour, t.minute)
    if slot.edition == "most-transferred-in":
        return (0, 13) <= hm < (1, 31)
    return (1, 43) <= hm < (2, 13) or (4, 13) <= hm < (5, 15)


def post_window(slot, now):
    local = now.astimezone(ET)
    start = slot_start(slot, local)
    return start <= local < start + timedelta(minutes=30)


def player_ids(article):
    if article.kind == "most_transferred_in":
        return [r["player"]["id"] for r in article.transfers]
    return [r["id"] for r in article.team_analysis["players"]]


def claimed_ids(snapshot, now, queue, ledger=None):
    """Reserve prior and pending player identities, including other staged editions."""
    ids = set()
    season, gw = season_id(snapshot, now), snapshot.gameweek()
    official = {p["id"] for p in snapshot.players}
    by_code = {p["code"]: p["id"] for p in snapshot.players if type(p.get("code")) is int}
    def walk(value):
        if isinstance(value, dict):
            pid = value.get("id")
            if type(pid) is int and pid in official and any(k in value for k in ("element_type", "photo_code", "now_cost", "position", "web_name")):
                ids.add(pid)
            code = value.get("photo_code")
            if type(code) is int and code in by_code:
                ids.add(by_code[code])
            for p in value.get("player_ids", []) or []:
                if type(p) is int and p in official:
                    ids.add(p)
            for key, item in value.items():
                if key not in ("fixtures", "history", "player_ids"):
                    walk(item)
        elif isinstance(value, (tuple, list)):
            for item in value:
                walk(item)
    for path in sorted(Path(queue).glob("*.json")):
        row = json.loads(path.read_text(encoding="utf-8"))
        if row.get("season") == season and row.get("gameweek") == gw:
            walk(row.get("facts") or {})
    for row in (ledger or {}).values():
        if row.get("season") == season and row.get("gw") == gw:
            walk(row)
    # Previous ported receipts store official photo codes, not element IDs.
    from .bot import read_state
    versions = Path(queue).parent / "state" / "ported_task_versions.json"
    for key, row in read_state(versions).items():
        if key.startswith(f"{season}:GW{gw}:") and row.get("confirmed"):
            ids.update(by_code[code] for code in row.get("last_player_ids", []) if code in by_code)
    # Existing semantic group keys encode verified club/photo codes. Require
    # the current season based on the actual receipt timestamp before joining.
    versions = Path(queue).parent / "state" / "editorial_versions.json"
    for key, row in read_state(versions).items():
        if not row.get("confirmed") or row.get("evidence", {}).get("gw") != gw:
            continue
        try:
            at = datetime.fromisoformat(row["timestamp"])
            if at.tzinfo is None or season_id(snapshot, at) != season:
                continue
        except (ValueError, TypeError, KeyError):
            continue
        for member in key.split(":", 2)[-1].split("|"):
            parts = member.split(":")
            if len(parts) == 2 and all(s.isdecimal() for s in parts):
                code = int(parts[1])
                if code in by_code:
                    ids.add(by_code[code])
        walk(row.get("evidence", {}))
    return frozenset(ids)


def reserve_legacy_article(article, snapshot, now, key, ledger_path):
    """Persist the IDs selected by a legacy article before an uncertain upload."""
    from .bot import read_state, write_state
    by_code = {p["code"]: p["id"] for p in snapshot.players if type(p.get("code")) is int}
    ids = {by_code[c.photo_code] for c in getattr(article, "cards", ()) if c.photo_code in by_code}
    if not ids:
        return
    ledger = read_state(ledger_path)
    ledger[key] = {"season": season_id(snapshot, now), "gw": article.gw,
                   "player_ids": sorted(ids), "reserved_at": now.isoformat()}
    write_state(ledger_path, ledger)


def conflicts(slot, snapshot, now, state, *, research=False):
    from .autonomous_schedule import SLOTS, eligible_on, special_triggers, publication_key, retryable
    from .schedule import legacy_slots
    from .telegram_spacing import GAP
    from .price_prediction_board import official_clock, price_schedule
    from .daily_price_schedule import enabled as new_daily_prices
    from .editorial_inputs import RequiredInput
    at = now if research else max(now, slot_start(slot, now))
    other_times = [(s.edition, slot_start(s, now)) for s in SLOTS if eligible_on(s, now)]
    other_times += [(name, now.astimezone(ET).replace(hour=h, minute=m, second=0, microsecond=0))
                    for name, (h,m) in legacy_slots(now).items()]
    from .unified_runner import rotation_target
    rotation_time = rotation_target(now)
    if rotation_time:
        other_times.append(("rotation-planner", rotation_time))
    other_times += [(s.edition, t) for s,t in special_triggers(snapshot, now) if t is not None and
                    retryable(state.get(publication_key(s, now, snapshot.gameweek(), season_id(snapshot, now)), {}))]
    try:
        update, _ = official_clock({"game_config": snapshot.game_config}, max(now, snapshot.fetched_at))
        check, post, _ = price_schedule(snapshot, now, update, state) if not new_daily_prices() else (None, None, None)
        if check is not None and post is not None:
            other_times.extend([("price-research", check), ("price-prediction", post)])
    except (RequiredInput, AttributeError):
        # The price lane itself fails closed without a verified clock.
        # Do not suppress unrelated verified research. The serialized
        # dispatcher and persisted cooldown prevent double sends.
        pass
    # Reserve the other new daily phase, the matrix/radar checks and the
    # existing overnight weekly checks, not merely their post times.
    local = now.astimezone(ET)
    ranges = [("radar-research",2,13,30),("radar-recovery",5,58,12)]
    for other in slots(now):
        if other.edition != slot.edition:
            other_times.append((other.edition, slot_start(other, now)))
            windows = [(0,13,78)] if other.edition == "most-transferred-in" else [(1,43,30),(4,13,62)]
            ranges.extend((other.edition+"-research",h,m,length) for h,m,length in windows)
    if local.weekday() in (4,5):
        ranges.extend([("matrix-research",3,13,30),("matrix-recovery",15,28,15)])
    if local.weekday() == 0:
        ranges.append(("legacy-monday-research",3,43,15))
    if local.weekday() == 1:
        ranges.append(("legacy-wildcard-research",3,13,15))
    at = at.astimezone(timezone.utc)
    distance = timedelta(minutes=15) if research else GAP
    reasons = [name for name,t in other_times if abs(t.astimezone(timezone.utc)-at) < distance]
    for name,h,m,length in ranges:
        start = local.replace(hour=h,minute=m,second=0,microsecond=0).astimezone(timezone.utc)
        if start < at+timedelta(minutes=15) and at < start+timedelta(minutes=length):
            reasons.append(name)
    return sorted(set(reasons))


def proof_valid(slot, row, season, gw, now):
    if not isinstance(row, dict):
        return False
    start = slot_start(slot, now)
    try:
        checked = datetime.fromisoformat(row["checked_at"])
        fetched = datetime.fromisoformat(row["source_at"])
        return (row["date"] == now.astimezone(ET).date().isoformat()
                and row["season"] == season and row["gw"] == gw
                and row["edition"] == slot.edition
                and checked.tzinfo is not None and fetched.tzinfo is not None
                and fetched <= checked and checked-fetched <= timedelta(minutes=30)
                and research_window(slot, checked)
                and verified_gap(row["checked_at"], start)
                and verified_gap(row["checked_at"], now)
                and (slot.edition != "most-transferred-in" or start.astimezone(timezone.utc)-checked.astimezone(timezone.utc) >= timedelta(hours=4))
                and len(set(row["player_ids"])) == (4 if slot.edition == "most-transferred-in" else 3))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def prepare(slot, snapshot, now, state, queue, ledger, clock):
    from .extra_posts import generate_extra
    from .fpl import upcoming_deadline
    if not research_window(slot, now) or conflicts(slot, snapshot, now, state, research=True):
        return False
    deadline = upcoming_deadline(snapshot)
    if not deadline or slot_start(slot, now) >= deadline:
        return False
    prior = state.get(RESEARCH_STATE, {}).get(slot.edition, {})
    if proof_valid(slot, prior, season_id(snapshot, now), snapshot.gameweek(), slot_start(slot, now)):
        return False
    article = generate_extra(KINDS[slot.edition], snapshot, now,
                             excluded_ids=claimed_ids(snapshot, now, queue, ledger))
    done = clock()
    row = {"date": now.astimezone(ET).date().isoformat(), "season": season_id(snapshot, now),
           "gw": snapshot.gameweek(), "edition": slot.edition, "checked_at": done.isoformat(),
           "source_at": snapshot.fetched_at.isoformat(), "player_ids": player_ids(article)}
    if not proof_valid(slot, row, row["season"], row["gw"], slot_start(slot, now)):
        return False
    state.setdefault(RESEARCH_STATE, {})[slot.edition] = row
    return True


def eligible(slot, snapshot, now, state):
    from .fpl import upcoming_deadline
    deadline = upcoming_deadline(snapshot)
    row = state.get(RESEARCH_STATE, {}).get(slot.edition)
    return (post_window(slot, now) and deadline is not None and now < deadline
            and not state.get(day_key(slot, now), {}).get("identity")
            and proof_valid(slot, row, season_id(snapshot, now), snapshot.gameweek(), now))


def validate_record(record, now, publish_at):
    slot = next((s for s in slots(publish_at) if s.edition == record.get("edition")), None)
    facts = record.get("facts") or {}
    if (slot is None or not post_window(slot, publish_at) or not post_window(slot, now)
            or now.astimezone(ET).date() != publish_at.astimezone(ET).date()
            or not proof_valid(slot, facts.get("research"), record["season"], record["gameweek"], publish_at)
            or not proof_valid(slot, facts.get("research"), record["season"], record["gameweek"], now)):
        raise ValueError("Daily cutover requires verified research and its exact publication window")
    ids = facts.get("player_ids") or []
    if len(ids) != (4 if slot.edition == "most-transferred-in" else 3) or len(set(ids)) != len(ids) or not all(type(pid) is int for pid in ids):
        raise ValueError("Daily cutover requires distinct verified player IDs")
    return f"chatgpt:{publish_at.astimezone(ET).date()}:cutover:{slot.edition}"
