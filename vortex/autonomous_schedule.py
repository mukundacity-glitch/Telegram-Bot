"""Additional editorial slots; original news/legacy slots remain separate."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .schedule import RETIRED_POSITION_WATCHES

ET = ZoneInfo('America/New_York')


@dataclass(frozen=True)
class Slot:
    task: str
    edition: str
    hour: int
    minute: int = 20
    series_gw: int | None = None
    series_day: int | None = None
    weekday: int | None = None
    display_name: str = ""
    price_update_at: str | None = None


RETIRED_EDITIONS = {
    "wildcard-draft", "striker-watch", "thursday-attacking-zones", "gw-key-players",
    "captaincy", "captaincy-showdown", "deadline-watch",
    "market-verdict", "transfer_suggestions", "transfer-suggestions",
    "four-team-targets", "transfer-desk", "transfer",
    "availability-transfer-decisions", "rank-booster", "fixture-targets",
    "confirmed-price-changes", "friday-rotation-planner",
    "start_bench", "squad-surgery", "transfer-market-team-news", "four-midfielders", "captain-differential",
    "player-radar-comparison", "positional-vulnerability",
    *RETIRED_POSITION_WATCHES,
}

SERIES = Slot('task2', 'weekly-analysis', 12, 30)
SERIES_STATE = '_weekly_analysis'
AFTERNOON = Slot('task2', 'afternoon-rotation', 13, 30)
SCOUTING = Slot('task2', 'scouting-rotation', 14, 30, display_name='FPL Player Performance Comparisons')
CLOCK_CRON = '0,30 0-3,9-23 * * *'
WILDCARD = Slot('task2', 'wildcard-draft', 15, 30, weekday=1)
CHIP_STRATEGY = Slot('task2', 'chip-strategy', 16, 30, weekday=1,
                     display_name='FPL Chip Strategy')
SHOT_QUALITY = Slot('task2', 'assists-vs-shot-quality', 16, 30, weekday=6,
                    display_name='Assists per 90 vs xG per Shot')

SUNDAY_CHANCES = Slot('task2', 'sunday-chance-watch', 20, 0, weekday=6,
                      display_name='Sunday Chance Watch')

MONDAY_DEFENCE = Slot('task2', 'monday-defence-watch', 20, 0, weekday=0,
                      display_name='Monday FPL Intelligence: Five Picks, Defence & Shot Origins')
# Fill the previously unused 20:00 ET slots without modifying GitHub cron.
# One weekday-only edition per date; Sunday and Monday remain unchanged.
TUESDAY_SET_PIECES = Slot('task2', 'tuesday-set-pieces', 20, 0, weekday=1,
                         display_name='FPL Set-Piece Takers')
WEDNESDAY_PREDICTED_XG = Slot('task2', 'wednesday-predicted-xg', 20, 0, weekday=2,
                             display_name='Predicted Team xG')
THURSDAY_ATTACKING_ZONES = Slot('task2', 'thursday-attacking-zones', 20, 0, weekday=3,
                               display_name='Attacking Zones • Shot Origins')
FRIDAY_ROTATION_PLANNER = Slot('task2', 'friday-rotation-planner', 20, 0, weekday=4,
                              display_name='Two-Club Rotation Planner')
SATURDAY_FDR_GRID = Slot('task2', 'saturday-fdr-grid', 20, 0, weekday=5,
                         display_name='Six-Gameweek FDR Grid')
EVENING_INTELLIGENCE_SLOTS = (
    TUESDAY_SET_PIECES, WEDNESDAY_PREDICTED_XG,
    SATURDAY_FDR_GRID,
)
EVENING_WATCH_SLOTS = (SUNDAY_CHANCES, MONDAY_DEFENCE, *EVENING_INTELLIGENCE_SLOTS)

PASSING_CREATORS = Slot('task2', 'passing-creators', 16, 30, weekday=2,
                        display_name='Completed Passes vs Chances Created')
BONUS_MAGNETS = Slot('task2', 'bonus-magnets', 16, 30, weekday=5,
                     display_name='FPL Bonus Magnets')
TOP_100K_OWNERSHIP = Slot('task2', 'top-100k-ownership', 22, 30, weekday=5,
                          display_name='Top 100k Ownership')
SATURDAY_BOARDS = (BONUS_MAGNETS, TOP_100K_OWNERSHIP)

SLOTS = (
    SERIES,
    AFTERNOON,
    SCOUTING,
    PASSING_CREATORS,
    BONUS_MAGNETS,
    SHOT_QUALITY,
    CHIP_STRATEGY,
    *EVENING_WATCH_SLOTS,
    Slot('three_daily', 'vortex-captain', 21, 0),
    TOP_100K_OWNERSHIP,
)
# Editorial slots are TIME-based catch-up slots, not bound to one cron string:
# a delayed, cancelled or dropped GitHub run can never lose an edition because
# the next run posts whatever is due and not yet closed for the Eastern day.
BY_CRON = {}
# Historical cron aliases are kept for direct invocations. The production
# heartbeat runs all UTC hours and uses publishing_window.allowed at runtime.
CATCHUP_CRONS = {f'{m} {h} * * *' for h in range(5, 23) for m in (10, 40)}
NEWS_CRONS = {f'5 {hour} * * *' for hour in range(6, 23)}
SPECIAL_CRONS = {f'35 {hour} * * *' for hour in range(5, 23)}
OUTBOX_CRONS = {f'50 {hour} * * *' for hour in range(5, 23)}
SPECIAL_EDITIONS = ('chance-creators','captaincy-comparison','value-board','start-bench-board','final-gameweek-news','market-trends-next-five')
CLOSED = {'delivered', 'already-delivered', 'no-new-facts', 'checked'}
MAX_ATTEMPTS = 3


def slot_for(cron):
    return BY_CRON.get((cron or '').strip())


def season_id(snapshot, now):
    start = next((datetime.fromisoformat(e["deadline_time"].replace("Z", "+00:00"))
                  for e in snapshot.events if e.get("id") == 1), now)
    year = start.year if start.month >= 7 else start.year - 1
    return f"{year}-{(year+1)%100:02d}"


def publication_key(slot, now, gw, season=None):
    if slot.edition == 'price-prediction':
        if not slot.price_update_at:
            raise ValueError('Verified price update timestamp required')
        return f'{season}:GW{gw}:price_changes:price-prediction'
    if slot.weekday is not None or slot in (AFTERNOON, SCOUTING):
        return f'{now.astimezone(ET).date()}:{slot.task}:{slot.edition}'
    if slot.series_day is not None:
        return f'{season}:GW{slot.series_gw}:{slot.task}:{slot.edition}:day{slot.series_day}'
    if slot.edition in SPECIAL_EDITIONS:
        return f'{season or str(now.year)}:GW{gw}:task1:{slot.edition}'
    key = f"{now.astimezone(ET).date()}:{slot.task}:{slot.edition}:GW{gw}"
    if slot.task == 'press_news':
        # Keep the existing evening receipt key after moving the send to 19:15.
        minute = 0 if slot.hour == 19 else slot.minute
        return key + f':{slot.hour:02d}{minute:02d}'
    return key


def slot_start(slot, now):
    day = now.astimezone(ET).date()
    return datetime(day.year, day.month, day.day, slot.hour, slot.minute, tzinfo=ET)


def eligible_on(slot, now):
    return valid_weekday(slot, now.astimezone(ET).weekday())


def valid_weekday(slot, weekday):
    if weekday == 0 and slot in (AFTERNOON, SCOUTING):
        return False  # Only their Monday identities (#8 and #9) were removed.
    return slot.weekday is None or slot.weekday == weekday


def retryable(row):
    return row.get('status') not in CLOSED and row.get('attempts', 0) < MAX_ATTEMPTS


# Slot 6 uses the existing Saturday edition and serialized GitHub heartbeat.
FDR_RESEARCH_STATE = '_weekly_fdr_research'


def fdr_phase(now):
    local = now.astimezone(ET)
    if local.weekday() != 5:
        return None
    minute = local.hour * 60 + local.minute
    if 3 * 60 + 13 <= minute < 3 * 60 + 43 or 15 * 60 + 28 <= minute < 17 * 60:
        return 'research'
    if 20 * 60 <= minute < 20 * 60 + 30:
        return 'post'
    return None


def fdr_research_valid(state, snapshot, now):
    from .research_gap import verified_gap
    row = state.get(FDR_RESEARCH_STATE, {})
    return (fdr_phase(now) == 'post'
            and verified_gap(row.get('checked_at'), slot_start(SATURDAY_FDR_GRID, now))
            and verified_gap(row.get('checked_at'), now)
            and row.get('date') == now.astimezone(ET).date().isoformat()
            and row.get('gw') == snapshot.gameweek()
            and row.get('season') == season_id(snapshot, now)
            and row.get('verified') is True)


def catchup_slots(now, state, gw, season=None, limit=3):
    """Slots already due today with remaining attempts, oldest first."""
    return [
        slot for slot in sorted(SLOTS, key=lambda s: (s.hour, s.minute))
        if slot != SERIES and eligible_on(slot, now) and now >= slot_start(slot, now)
        and (slot != SATURDAY_FDR_GRID or (fdr_phase(now) == 'post'
             and not state.get(publication_key(slot, now, gw, season), {}).get('identity')))
        and retryable(state.get(publication_key(slot, now, gw, season), {}))
    ][:limit]


SPECIAL_LEAD_HOURS = {
    'captaincy-comparison': 36, 'value-board': 27,
    'start-bench-board': 8, 'final-gameweek-news': 5,
}


def special_triggers(snapshot, now):
    """Return each special and its trigger, or None while awaiting an event."""
    gw = snapshot.gameweek()
    future = [f for f in snapshot.fixtures if f.get('event') == gw and f.get('kickoff_time')]
    if not gw or not future:
        return []
    first = min(datetime.fromisoformat(f['kickoff_time'].replace('Z', '+00:00')) for f in future)
    from .fpl import upcoming_deadline
    deadline = upcoming_deadline(snapshot)
    if deadline is None or now >= deadline:
        return []
    triggers = {name: first - timedelta(hours=hours) for name, hours in SPECIAL_LEAD_HOURS.items()}
    previous = [f for f in snapshot.fixtures if f.get('event') == gw - 1]
    event = next((e for e in snapshot.events if e.get('id') == gw - 1), {})
    last = max((datetime.fromisoformat(f['kickoff_time'].replace('Z', '+00:00'))
                for f in previous if f.get('kickoff_time')), default=None)
    if last is None or now <= last + timedelta(hours=24):
        triggers['market-trends-next-five'] = (
            last if last and event.get('finished') and all(f.get('finished') for f in previous) else None
        )
    from .deadline_priority import enabled as deadline_protected
    if deadline_protected():
        triggers.pop('value-board', None)  # Only through the verified post-press lane.
    chance_time = first.astimezone(ET).replace(hour=6, minute=0, second=0, microsecond=0) - timedelta(days=2)
    if last is not None and chance_time == last:
        chance_time += timedelta(minutes=10)
    triggers['chance-creators'] = chance_time
    return [
        (Slot('task1', name, now.astimezone(ET).hour, 35), trigger)
        for name, trigger in triggers.items()
    ]


def due_specials(snapshot, now, state):
    gw, season = snapshot.gameweek(), season_id(snapshot, now)
    return [slot for slot, trigger in special_triggers(snapshot, now)
            if trigger is not None and trigger <= now
            and retryable(state.get(publication_key(slot, now, gw, season), {}))]


def weekly_analysis_slot(snapshot, now, state):
    """Regular Mon–Sun analysis, finishing any pre-migration cohort first.

    Keep the original season/GW/topic receipt keys. A topic already delivered
    for the latest completed GW is not regenerated during an international
    break or because its scheduled weekday changed.
    """
    from dataclasses import replace
    from .fpl import latest_completed_gw

    latest = latest_completed_gw(snapshot)
    if latest is None or now < slot_start(SERIES, now):
        return None
    season = season_id(snapshot, now)
    today = now.astimezone(ET).date()
    tracker = state.get(SERIES_STATE, {})
    if tracker.get('season') == season:
        elapsed = (today - datetime.fromisoformat(tracker['start']).date()).days
        if 0 <= elapsed < 7:
            return (replace(SERIES, series_gw=tracker['gw'], series_day=elapsed+1)
                    if elapsed else None)
    return replace(SERIES, series_gw=latest, series_day=today.weekday()+1) if today.weekday() else None


def schedule_catalogue():
    """Derive the 40 regular and eight event-driven permanent graphic IDs."""
    from .graphic_numbers import CATALOG, ACTIVE_CATALOG, PRESS_REPORT_KEY, graphic_key
    from .schedule import SLOT_HOURS

    regular = set(SLOT_HOURS)
    for slot in SLOTS:
        for weekday in range(7):
            if not valid_weekday(slot, weekday) or (slot == SERIES and weekday == 0):
                continue
            day = weekday + 1 if slot == SERIES else None
            regular.add(graphic_key(slot.edition, weekday, day))
    # The existing news rotation is scanned on the regular heartbeat;
    # its own eligibility and receipt checks still govern actual publication.
    regular.add('news-rotation-planner')
    dynamic = set(SPECIAL_EDITIONS) | {PRESS_REPORT_KEY, 'price-prediction'}
    if (None in regular or regular & dynamic or regular | dynamic != set(ACTIVE_CATALOG)
            or len(regular) != 40 or len(dynamic) != 8):
        raise ValueError('Scheduled catalogue must cover 40 regular and 8 dynamic identities')
    return tuple(key for key in CATALOG if key in regular), tuple(key for key in CATALOG if key in dynamic)
